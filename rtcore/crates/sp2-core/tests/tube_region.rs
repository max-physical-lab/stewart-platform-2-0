//! A balance is certified as a region, the whole tilt cone about the ball's pivot, not only as a chain of targets (`engine/region.rs`, #1888): the filter
//! follows it at once, and the region ends with its stream, or 1 s after its last target expired even if the same balance goes on. On two REAL balance
//! streams and eight patterns at the edge of the cone.
#![allow(clippy::unwrap_used)]

use sp2_core::LEGS;
use sp2_core::engine::modes::ControlMode;
use sp2_core::engine::tube::{E_MM, Tube, ball_dist};
use sp2_core::engine::{Abandon, ControlEngine, EngineCmd, TickInput, TickOutput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::wire::BoardState;

mod common;
use common::{filter, lerp, make_status};

type P = [f64; LEGS];
const DT: f64 = 1.0 / 800.0;
/// The host's stream rate.
const STREAM_HZ: f64 = 120.0;

/// Two REAL balance streams and the rig they ran on (`rtcore/testdata/balance_stream.json`).
struct Tape {
    ik: CrankIK,
    home: [f64; 3],
    pivot: [f64; 3],
    cap_deg: f64,
    doc: serde_json::Value,
}

fn vec3(v: &serde_json::Value) -> [f64; 3] {
    std::array::from_fn(|i| v[i].as_f64().unwrap())
}

impl Tape {
    fn load() -> Self {
        let doc: serde_json::Value =
            serde_json::from_str(include_str!("../../../testdata/balance_stream.json")).unwrap();
        let legs = std::array::from_fn(|i| {
            let g = &doc["legs"][i];
            LegGeom {
                upper: vec3(&g["upper"]),
                pivot: vec3(&g["pivot"]),
                e1: vec3(&g["e1"]),
                e2: vec3(&g["e2"]),
                w: vec3(&g["w"]),
                c: g["c"].as_f64().unwrap(),
                rod: g["rod"].as_f64().unwrap(),
            }
        });
        Self {
            ik: CrankIK::new(vec3(&doc["center"]), legs),
            home: vec3(&doc["home"]),
            pivot: vec3(&doc["pivot"]),
            cap_deg: doc["cap_deg"].as_f64().unwrap(),
            doc,
        }
    }

    /// The plate tilted by (roll, pitch) about the ball's pivot, as `kin/tilt.py` `about` places it.
    fn tilted(&self, roll: f64, pitch: f64) -> P {
        let (r, c) = (rpy_matrix(roll, pitch, 0.0), self.pivot);
        let at = |i: usize| {
            self.home[i] + c[i] - (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2])
        };
        [at(0), at(1), at(2), roll, pitch, 0.0]
    }

    fn region(&self) -> TiltRegion {
        TiltRegion::new(self.home, self.pivot, self.cap_deg).unwrap()
    }

    /// How far (ball metric, mm) `x` stands from the cone's pose of the same tilt; a tilt past the cap is no pose of the cone.
    fn off_cone(&self, x: &P) -> f64 {
        let lean = (x[3].to_radians().cos() * x[4].to_radians().cos()).acos();
        if lean.to_degrees() > self.cap_deg {
            return f64::INFINITY;
        }
        ball_dist(x, &self.tilted(x[3], x[4]))
    }

    /// The stream of `name`: each target's time (s) and pose.
    fn stream(&self, name: &str) -> Vec<(f64, P)> {
        let row = |r: &serde_json::Value| {
            let [t, roll, pitch] = vec3(r);
            (t, self.tilted(roll, pitch))
        };
        self.doc[name].as_array().unwrap().iter().map(row).collect()
    }
}

/// The engine with the drives on and the plate standing at `pose`, and what drives it on.
struct Bench {
    eng: ControlEngine,
    t: f64,
    seq: u16,
    q: P,
    /// The oldest command the plate followed, s.
    oldest: f64,
}

impl Bench {
    fn at(ik: CrankIK, pose: &P) -> Self {
        let q = ik.solve(pose, None, None).unwrap();
        let eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 64);
        let mut b = Self {
            eng,
            t: 0.0,
            seq: 0,
            q,
            oldest: 0.0,
        };
        for state in [
            BoardState::Off,
            BoardState::Off,
            BoardState::On,
            BoardState::On,
        ] {
            b.tick(state);
        }
        assert!(
            ball_dist(&b.eng.setpoint, pose) < 1e-3,
            "the plate stands at {:?}",
            b.eng.setpoint
        );
        b
    }

    fn tick(&mut self, state: BoardState) -> TickOutput {
        self.tick_after(DT, state)
    }

    fn tick_after(&mut self, dt: f64, state: BoardState) -> TickOutput {
        self.t += dt;
        let out = self.eng.step(TickInput {
            t: self.t,
            link_t: self.t,
            link_up: true,
            status: Some(make_status(self.seq, state, self.t, self.q)),
            emergency_stop: false,
        });
        self.seq = self.seq.wrapping_add(1);
        assert!(out.tripped.is_none(), "tripped: {:?}", out.tripped);
        if let Some(sent) = out.send_q {
            self.q = sent;
        }
        self.oldest = self.oldest.max(out.aim_age_s);
        out
    }

    /// Drives `stream` from now on, each target at its own time, and gives the pose commanded on every tick and the last tick's output.
    fn play(&mut self, stream: &[(f64, P)]) -> (Vec<(f64, P)>, TickOutput) {
        let (t0, mut path, mut next, mut out) = (self.t, Vec::new(), 0, None);
        while next < stream.len() {
            while next < stream.len() && stream[next].0 <= self.t + DT - t0 {
                self.send(stream[next].1);
                next += 1;
            }
            out = Some(self.tick(BoardState::On));
            path.push((self.t - t0, self.eng.setpoint));
        }
        (path, out.unwrap())
    }

    /// The host's word for its next stream, as `resume_motion` brings it.
    fn say(&mut self, region: Option<TiltRegion>) {
        assert!(self.eng.apply_cmd(EngineCmd::StreamRegion(region)));
    }

    fn send(&mut self, pose: P) {
        assert!(self.eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose,
            expires_at: self.t + 0.1,
        }));
    }
}

/// What the ball metric reads of two equal poses, mm: the angle is an `acos` near 1, good to some 1e-8 rad.
const SAME_POSE_MM: f64 = 1e-5;

/// How late (s) the plate's tilt runs behind the stream, by the second: the delay whose copy of the stream lies nearest to it.
fn lags(path: &[(f64, P)], stream: &[(f64, P)]) -> Vec<f64> {
    let sent = |t: f64| &stream[stream.partition_point(|s| s.0 <= t).max(1) - 1].1;
    let miss = |w: &[(f64, P)], late: f64| -> f64 {
        w.iter()
            .map(|(t, x)| {
                let s = sent(t - late);
                (x[3] - s[3]).powi(2) + (x[4] - s[4]).powi(2)
            })
            .sum()
    };
    path.as_chunks::<800>()
        .0
        .iter()
        .map(|w| {
            (0..300)
                .map(|k| f64::from(k) * 0.005)
                .min_by(|a, b| miss(w, *a).total_cmp(&miss(w, *b)))
                .unwrap()
        })
        .collect()
}

/// A balance is followed as it is commanded: on two REAL streams the plate stays within 0.1 s of the law's tilt from the first second to the last, and
/// every pose it is sent to lies on the certified cone. (Aimed along the chain it fell behind by more every second, 0.7 s after seven.) The command
/// it follows is the newest on every tick: none is older than the stream's longest gap.
#[test]
fn a_real_balance_stream_is_followed_without_falling_behind() {
    let tape = Tape::load();
    for name in ["a", "b"] {
        let stream = tape.stream(name);
        let mut b = Bench::at(tape.ik, &stream[0].1);
        b.say(Some(tape.region()));
        let (path, out) = b.play(&stream);
        let late = lags(&path, &stream);
        assert!(
            late.iter().all(|&s| s <= 0.1),
            "{name}: s behind the stream, by the second: {late:?}"
        );
        let gap = stream
            .windows(2)
            .map(|w| w[1].0 - w[0].0)
            .fold(0.0, f64::max);
        assert!(
            (DT..=gap + DT + 1e-9).contains(&b.oldest),
            "{name}: a command {} s old, the stream's longest gap is {gap} s",
            b.oldest
        );
        assert_eq!((out.tube_exits, out.tube_overflow), (0, 0), "{name}");
        assert_eq!(
            (out.crank_shortfalls, out.crank_unverified),
            (0, 0),
            "{name}"
        );
        let off = path
            .iter()
            .map(|(_, x)| tape.off_cone(x))
            .fold(0.0, f64::max);
        assert!(
            off < SAME_POSE_MM,
            "{name}: {off} mm off the certified cone"
        );
    }
}

/// A whole balance as the host streams it: the way home to the cone, the law, and in the middle of it the 6 mm nudge that tells a still ball
/// (`control/ballgate.py`), whose targets are off the cone: the filter goes along the chain there and back into the cone after, with no jump (the guard,
/// which trips the engine, reads every tick) and with no tube exit on this stream.
#[test]
fn a_balance_enters_and_leaves_its_region_without_a_jump() {
    let tape = Tape::load();
    let level = tape.tilted(0.0, 0.0);
    let mut start = level;
    start[2] -= 8.0;
    start[5] = 3.0;
    let mut stream: Vec<(f64, P)> = (0..=120)
        .map(|k| {
            let s = f64::from(k) / 120.0;
            (0.6 * s, lerp(&start, &level, s * s * (3.0 - 2.0 * s)))
        })
        .collect();
    let balance: Vec<_> = tape.stream("a").into_iter().filter(|s| s.0 < 4.0).collect();
    stream.extend(balance.iter().map(|(t, p)| {
        let s = ((t - 2.0) / 0.8).clamp(0.0, 1.0);
        let mut p = *p;
        p[0] += 6.0 * 64.0 * (s * (1.0 - s)).powi(3);
        (t + 0.605, p)
    }));
    let mut b = Bench::at(tape.ik, &start);
    b.say(Some(tape.region()));
    let (path, out) = b.play(&stream);
    assert_eq!((out.tube_exits, out.tube_overflow), (0, 0));
    assert_eq!(out.crank_shortfalls, 0);
    let nudged = |t: f64| (2.6..3.6).contains(&t);
    assert!(
        path.iter()
            .any(|(t, x)| nudged(*t) && tape.off_cone(x) > 3.0),
        "the plate was not nudged"
    );
    let after = path.iter().filter(|(t, _)| *t > 3.8);
    let off = after.map(|(_, x)| tape.off_cone(x)).fold(0.0, f64::max);
    assert!(off < 0.01, "{off} mm off the cone after the nudge");
    let late = *lags(&path, &stream).last().unwrap();
    assert!(late <= 0.1, "{late} s behind after the nudge");
}

type End = (&'static str, fn(&mut Bench));

/// A region ends with the stream it was said for: after a hold, a Stop, a lost link, a host stall, a planned move, after a second with no target (also when
/// the same stream then goes on), and at the next stream's own word, a stream is followed as one no region was ever said for.
#[test]
fn a_region_does_not_outlive_its_stream() {
    let tape = Tape::load();
    let stream: Vec<_> = tape.stream("a").into_iter().filter(|s| s.0 < 3.0).collect();
    let level = stream[0].1;
    // what ends the balance before, and how many ticks pass until the next stream
    let ends: [End; 7] = [
        ("a hold", |b| assert!(b.eng.apply_cmd(EngineCmd::Hold))),
        ("a Stop", |b| assert!(b.eng.apply_cmd(EngineCmd::Stop))),
        // (what the daemon's intake asks of the engine: rt_loop.rs)
        ("a lost link", |b| {
            b.eng.invalidate_motion(Abandon::LinkInterrupted);
        }),
        ("a host stall", |b| {
            b.tick_after(0.3, BoardState::On);
        }),
        ("a planned move", |b| {
            let stay = [b.eng.setpoint; 8];
            assert!(b.eng.traj.load(1, DT, &stay, &[[0.0; LEGS]; 8]));
            assert!(b.eng.apply_cmd(EngineCmd::StartTrajectory { start_t: b.t }));
            for _ in 0..16 {
                b.tick(BoardState::On);
            }
            assert!(matches!(b.eng.mode, ControlMode::Hold { .. }));
        }),
        ("a second without a target", |b| {
            for _ in 0..900 {
                b.tick(BoardState::On);
            }
        }),
        ("the next stream's word", |b| b.say(None)),
    ];
    for (what, end) in ends {
        let run = |region: Option<TiltRegion>| {
            let mut b = Bench::at(tape.ik, &level);
            b.say(region);
            for _ in 0..80 {
                b.send(level);
                b.tick(BoardState::On);
            }
            end(&mut b);
            b.play(&stream).0
        };
        let (with, without) = (run(Some(tape.region())), run(None));
        let apart = with
            .iter()
            .zip(&without)
            .map(|(a, b)| ball_dist(&a.1, &b.1));
        let apart = apart.fold(0.0, f64::max);
        assert!(apart < SAME_POSE_MM, "after {what}: {apart} mm apart");
    }
}

/// A region whose stream never came is void a second later: the next stream is followed as one no region was said for.
#[test]
fn a_region_no_stream_came_for_lapses() {
    let tape = Tape::load();
    let stream: Vec<_> = tape.stream("a").into_iter().filter(|s| s.0 < 3.0).collect();
    let run = |region: Option<TiltRegion>| {
        let mut b = Bench::at(tape.ik, &stream[0].1);
        b.say(region);
        for _ in 0..810 {
            b.tick(BoardState::On);
        }
        b.play(&stream).0
    };
    let (with, without) = (run(Some(tape.region())), run(None));
    let apart = with
        .iter()
        .zip(&without)
        .map(|(a, b)| ball_dist(&a.1, &b.1))
        .fold(0.0, f64::max);
    assert!(apart < SAME_POSE_MM, "{apart} mm apart");
}

/// The next stream's word takes the region from under a balance in full motion: the filter goes on along the chain, with no jump, and off the way it
/// takes while the region stands.
#[test]
fn a_region_ended_in_motion_leaves_the_chain() {
    let tape = Tape::load();
    let (before, after): (Vec<_>, Vec<_>) = tape.stream("a").into_iter().partition(|s| s.0 < 4.0);
    let after: Vec<_> = after.into_iter().map(|(t, p)| (t - 4.0, p)).collect();
    let run = |then: Option<TiltRegion>| {
        let mut b = Bench::at(tape.ik, &before[0].1);
        b.say(Some(tape.region()));
        b.play(&before);
        b.say(then);
        let (path, out) = b.play(&after);
        assert_eq!((out.tube_exits, out.crank_shortfalls), (0, 0));
        path
    };
    let (ended, stands) = (run(None), run(Some(tape.region())));
    let apart = ended
        .iter()
        .zip(&stands)
        .map(|(a, b)| ball_dist(&a.1, &b.1))
        .fold(0.0, f64::max);
    assert!(
        apart > 1.0,
        "still followed as a region: {apart} mm apart at most"
    );
}

/// A balance whose targets stop coming brakes to rest on the certified cone.
#[test]
fn a_brake_of_a_balance_stays_on_the_cone() {
    let tape = Tape::load();
    for name in ["a", "b"] {
        for until in [3.0, 4.5, 6.0] {
            let stream: Vec<_> = tape
                .stream(name)
                .into_iter()
                .filter(|s| s.0 < until)
                .collect();
            let mut b = Bench::at(tape.ik, &stream[0].1);
            b.say(Some(tape.region()));
            b.play(&stream);
            let (from, mut out) = (b.eng.setpoint, b.tick(BoardState::On));
            for _ in 0..800 {
                out = b.tick(BoardState::On);
                let off = tape.off_cone(&b.eng.setpoint);
                assert!(
                    off < SAME_POSE_MM,
                    "{name} at {until}: {off} mm off the cone"
                );
            }
            assert!(matches!(b.eng.mode, ControlMode::Hold { .. }));
            assert!(ball_dist(&from, &b.eng.setpoint) > 0.5, "it was not moving");
            assert_eq!((out.tube_exits, out.crank_shortfalls), (0, 0));
        }
    }
}

/// Eight target patterns at the cap, `(name, azimuth in turns at time t)`; not the worst: a search finds 6.7 mm. The law never jumps so; the
/// filter meets each jump at its own full speed, along a chord of the disk whose far end is the edge.
type Edge = (&'static str, fn(f64) -> f64);
const EDGES: [Edge; 8] = [
    ("round at 0.5 Hz", |t| 0.5 * t),
    ("round at 1 Hz", |t| t),
    ("round at 3 Hz", |t| 3.0 * t),
    ("across every 0.25 s", |t| (4.0 * t).floor() * 0.5),
    ("a quarter every 0.15 s", |t| (t / 0.15).floor() * 0.25),
    ("a third every 0.2 s", |t| (5.0 * t).floor() / 3.0),
    ("anywhere every 0.1 s", |t| {
        ((10.0 * t).floor() * 0.618_034).fract()
    }),
    ("anywhere every target", |t| {
        ((120.0 * t).floor() * 0.618_034).fract()
    }),
];
/// Tick spacings (s): the grid's, one uneven within the loop's pacing, and the same with stalls of 5 and 12 ms. (The filter steps up to
/// 25 ms, but at the speed these jumps give it, over 80 deg/s of crank, a step that long is a jump the guard trips on: `safety/accel.rs`, 2 deg.)
const SPACINGS: [&[f64]; 3] = [
    &[DT],
    &[0.65e-3, 1.25e-3, 2.4e-3, 0.7e-3, 1.9e-3],
    &[
        1.25e-3, 0.65e-3, 5.0e-3, 1.25e-3, 12.0e-3, 0.65e-3, 1.25e-3, 2.4e-3, 0.7e-3,
    ],
];

/// The region is tested at three points of the filter's way (where it is, where it would stop, the target); this measures the rest of the way.
/// The filter is driven round and across the very edge of the cone, at uneven spacings, and left without a target every second so that it brakes at
/// speed: on these eight patterns and three spacings it stays within the certificate's ball and the tube counts no exit; other jumping targets
/// take it farther.
#[test]
fn eight_edge_patterns_stay_in_the_ball() {
    let tape = Tape::load();
    let region = tape.region();
    let mut coords = Tube::new();
    coords.enter(&ZERO_POSE, Some(region));
    let mut worst = 0.0f64;
    for (name, turns) in EDGES {
        for (n, spacings) in SPACINGS.iter().enumerate() {
            let mut b = Bench::at(tape.ik, &tape.tilted(0.0, 0.0));
            b.say(Some(region));
            let (t0, mut sent, mut far, mut out) = (b.t, -1.0, 0.0f64, None);
            for k in 0.. {
                let t = b.t - t0;
                if t > 6.0 {
                    break;
                }
                let target = (t * STREAM_HZ).floor();
                if target > sent && t.fract() < 0.75 {
                    sent = target;
                    let (s, c) = (turns(t) * std::f64::consts::TAU).sin_cos();
                    // (the lean at (roll, pitch) is at most their length, so this is the edge to 0.2 deg from inside)
                    b.send(tape.tilted(tape.cap_deg * c, tape.cap_deg * s));
                }
                out = Some(b.tick_after(spacings[k % spacings.len()], BoardState::On));
                far = far.max(region.dist(&coords.coords(&b.eng.setpoint)));
            }
            let out = out.unwrap();
            println!(
                "{name}, spacings {n}: {far:.3} mm, {} exits, {} shortfalls",
                out.tube_exits, out.crank_shortfalls
            );
            assert_eq!(out.tube_exits, 0, "{name}, spacings {n}: {far:.3} mm");
            worst = worst.max(far);
        }
    }
    println!("worst {worst:.3} mm of {E_MM}");
    assert!(worst <= E_MM);
}

/// The count against the region: a pose of the cone is certified however far it is from the target, one off the cone or past its cap is an exit; and
/// once the region is not in force, the chain alone counts.
#[test]
fn the_tube_counts_against_the_region_while_it_is_in_force() {
    let tape = Tape::load();
    let level = tape.tilted(0.0, 0.0);
    let mut tube = Tube::new();
    tube.enter(&level, Some(tape.region()));
    let mut f = filter();
    f.reset(tube.coords(&level));
    let target = tape.tilted(2.0, 0.0);
    assert_eq!(tube.aim(&f, DT, &target, 0.0), tube.coords(&target));
    let far = tape.tilted(-9.0, 12.0);
    assert!(tube.observe(&far).is_none(), "a certified pose is no exit");
    let mut off = far;
    off[1] += 1.2 * E_MM;
    let mut above = tape.tilted(0.0, 0.0);
    above[2] += 1.2 * E_MM;
    assert!(tube.observe(&above).is_some(), "off the cone in height");
    assert!(tube.observe(&far).is_none());
    let exit = tube.observe(&off).unwrap();
    assert_eq!(
        exit.pose, off,
        "the pose is told, not the filter's coordinates"
    );
    assert!((exit.dist - 1.2 * E_MM).abs() < 1e-9);
    assert!(tube.observe(&far).is_none());
    assert!(
        tube.observe(&tape.tilted(tape.cap_deg + 0.3, 0.0))
            .is_none()
    );
    assert!(
        tube.observe(&tape.tilted(tape.cap_deg + 1.0, 0.0))
            .is_some()
    );
    assert!(tube.observe(&target).is_none());
    tube.certify(None);
    let exit = tube.observe(&far);
    assert!(exit.is_some(), "the region is not in force");
    let (said, is) = (exit.unwrap().dist, ball_dist(&far, &target));
    assert!(
        said >= is,
        "the count reads {said} mm where the poses are {is} mm apart"
    );
    tube.certify(Some(tape.region()));
    assert!(tube.observe(&far).is_none(), "the same stream said again");
    assert_eq!(tube.exits(), 4);
}

/// The filter's coordinates stand for their pose, and the distance from the region there bounds the ball metric's distance to a certified pose.
#[test]
fn the_region_s_distance_bounds_the_distance_to_a_certified_pose() {
    let tape = Tape::load();
    let region = tape.region();
    let mut tube = Tube::new();
    tube.enter(&ZERO_POSE, Some(region));
    for k in 0..100 {
        let u = |n: u32| (f64::from(k * n + n) * 0.618_034).fract() * 2.0 - 1.0;
        let x = [
            3.0 * u(3),
            3.0 * u(5),
            32.5 + 3.0 * u(7),
            17.0 * u(11),
            17.0 * u(13),
            2.0 * u(17),
        ];
        let y = tube.coords(&x);
        assert!(ball_dist(&tube.pose(&y), &x) < SAME_POSE_MM);
        // the least distance to the cone's poses about the pose's own tilt, by a fine search
        let mut best = f64::INFINITY;
        for i in -40..=40 {
            for j in -40..=40 {
                let p = tape.tilted(x[3] + f64::from(i) * 0.1, x[4] + f64::from(j) * 0.1);
                if tape.off_cone(&p) == 0.0 {
                    best = best.min(ball_dist(&x, &p));
                }
            }
        }
        let d = region.dist(&y);
        assert!(best <= d + 0.6, "{x:?}: {best} mm away, said {d}");
    }
}
