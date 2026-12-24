//! A balance is certified as a region, the whole tilt cone about the ball's pivot, not only as a chain of targets (`engine/region.rs`, #1888): the filter
//! follows it at once, and the region ends with its stream, or 1 s after its last target expired even if the same balance goes on. On two REAL balance
//! streams, sweeps of the whole cone and eight patterns at its edge.
#![allow(clippy::unwrap_used)]

use sp2_core::LEGS;
use sp2_core::engine::modes::ControlMode;
use sp2_core::engine::tube::{AIM_MM, E_MM, Tube, ball_dist};
use sp2_core::engine::{Abandon, ControlEngine, EngineCmd, TickInput, TickOutput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::safety::accel::AccelGuard;
use sp2_core::tag_grid::{A_G, V_G, filter_spacing_window};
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
    guard: AccelGuard,
    /// The highest the board has read of the cranks sent (deg/s^2).
    peak: f64,
    /// The furthest one frame has turned a crank (deg).
    stride: f64,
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
            guard: AccelGuard::new(),
            peak: 0.0,
            stride: 0.0,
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
            let turned = sent.iter().zip(&self.q).map(|(a, b)| (a - b).abs());
            self.stride = turned.fold(self.stride, |most, d| most.max(d.to_degrees()));
            self.q = sent;
            assert!(self.guard.push(self.t, &sent).is_ok());
            let read = self.guard.last_a.iter().flatten();
            self.peak = read.fold(self.peak, |most, a| most.max(*a));
        }
        out
    }

    /// Drives `stream` from now on, each target at its own time, and gives the pose commanded on every tick and the last tick's output.
    fn play(&mut self, stream: &[(f64, P)]) -> (Vec<(f64, P)>, TickOutput) {
        self.play_at(stream, |_| DT)
    }

    /// `play`, tick `k` at `spacing(k)` (s) after the one before.
    fn play_at(
        &mut self,
        stream: &[(f64, P)],
        spacing: impl Fn(usize) -> f64,
    ) -> (Vec<(f64, P)>, TickOutput) {
        let (t0, mut path, mut next, mut out) = (self.t, Vec::new(), 0, None);
        while next < stream.len() {
            let dt = spacing(path.len());
            while next < stream.len() && stream[next].0 <= self.t + dt - t0 {
                self.send(stream[next].1);
                next += 1;
            }
            out = Some(self.tick_after(dt, BoardState::On));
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

/// How late (s, at most 0.2) the plate's tilt runs behind the stream, by the second: the delay whose copy of the stream lies nearest to it.
fn lags(path: &[(f64, P)], stream: &[(f64, P)]) -> Vec<f64> {
    let asked = |t: f64| {
        let k = stream
            .partition_point(|s| s.0 <= t)
            .clamp(1, stream.len() - 1);
        let ((t0, a), (t1, b)) = (&stream[k - 1], &stream[k]);
        lerp(a, b, ((t - t0) / (t1 - t0)).clamp(0.0, 1.0))
    };
    let miss = |w: &[(f64, P)], late: f64| -> f64 {
        w.iter()
            .map(|(t, x)| {
                let s = asked(t - late);
                (x[3] - s[3]).powi(2) + (x[4] - s[4]).powi(2)
            })
            .sum()
    };
    path.chunk_by(|a, b| a.0.floor() == b.0.floor())
        .map(|w| {
            (0..200)
                .map(|k| f64::from(k) * 0.001)
                .min_by(|a, b| miss(w, *a).total_cmp(&miss(w, *b)))
                .unwrap()
        })
        .collect()
}

/// The spacings the board can show (s, tick `k`), and the longest of each: the grid's, the least, the grid's with the greatest every quarter of a
/// second, the least and the greatest in turn, and any between.
type Spacing = (&'static str, f64, fn(usize) -> f64);
fn spacings() -> [Spacing; 5] {
    fn window() -> (f64, f64) {
        filter_spacing_window(800.0)
    }
    [
        ("the grid's", DT, |_| DT),
        ("the least", window().0, |_| window().0),
        ("the greatest now and then", window().1, |k| {
            if k % 180 == 179 { window().1 } else { DT }
        }),
        ("the least and the greatest", window().1, |k| {
            if k % 2 == 0 { window().0 } else { window().1 }
        }),
        ("any", window().1, |k| {
            window().0 * (window().1 / window().0).powf((k as f64 * 0.618_034).fract())
        }),
    ]
}

/// The board never read more than the budget of the cranks sent, no frame turned a crank further than the cone's speed does in the longest one, and every
/// step was one the crank check proved.
fn within_the_budget(what: &str, b: &Bench, out: &TickOutput) {
    assert!(
        b.peak <= A_G * (1.0 + 1e-9),
        "{what}: the board read {:.0} of {A_G:.0} deg/s^2",
        b.peak
    );
    let longest = V_G * filter_spacing_window(800.0).1;
    assert!(
        b.stride <= longest,
        "{what}: a frame turned a crank {:.3} of {longest:.3} deg",
        b.stride
    );
    assert_eq!(
        (out.crank_shortfalls, out.crank_unverified),
        (0, 0),
        "{what}"
    );
}

/// `within_the_budget`, and the tube counts no exit.
fn certified_within_the_budget(what: &str, b: &Bench, out: &TickOutput) {
    within_the_budget(what, b, out);
    assert_eq!((out.tube_exits, out.tube_overflow), (0, 0), "{what}");
}

/// What the tracker itself is late by (s): `2 / omega`, critically damped at 135 rad/s.
const TRACKER_S: f64 = 2.0 / 135.0;

/// A balance is followed as it is commanded, at every spacing the board can show: on two REAL streams the plate is late by the tracker's own time, the
/// time to the next target and the longest tick, and by nothing the crank budget adds (#1906); the board reads no more than that budget, and every
/// pose it is sent to lies on the certified cone. (Aimed along the chain it fell behind by more every second, 0.7 s after seven.)
#[test]
fn a_real_balance_stream_is_followed_without_falling_behind() {
    let tape = Tape::load();
    for name in ["a", "b"] {
        let stream = tape.stream(name);
        for (what, longest, spacing) in spacings() {
            let what = format!("{name}, {what}");
            let mut b = Bench::at(tape.ik, &stream[0].1);
            b.say(Some(tape.region()));
            let (path, out) = b.play_at(&stream, spacing);
            let late = lags(&path, &stream);
            let own = TRACKER_S + 1.0 / STREAM_HZ + longest;
            assert!(
                late.iter().all(|&s| s <= own),
                "{what}: s behind the stream, by the second: {late:?}, over {own}"
            );
            certified_within_the_budget(&what, &b, &out);
            let off = path
                .iter()
                .map(|(_, x)| tape.off_cone(x))
                .fold(0.0, f64::max);
            assert!(
                off < SAME_POSE_MM,
                "{what}: {off} mm off the certified cone"
            );
        }
    }
}

/// The greatest tilt rate the law asks on this rig (deg/s), through level and at the cap (`control/feasible.py`, a golf ball): 64 deg/s of crank,
/// 1.6 deg in the longest tick, where a frame may step 2.
const LAW_DEG_S: [f64; 2] = [68.7, 52.6];

/// Wherever on the cone a balance is and whichever way the cranks turn, the board reads within the budget at every spacing: swept through level along
/// every direction and round the cap both ways as fast as the law goes, and stopped at speed.
#[test]
fn the_whole_cone_is_swept_and_stopped_within_the_budget_at_every_spacing() {
    let tape = Tape::load();
    let cap = tape.cap_deg;
    let at = |lean: f64, turn: f64| tape.tilted(lean * turn.cos(), lean * turn.sin());
    let across = (0..6).map(|k| {
        let turn = f64::from(k) * std::f64::consts::PI / 6.0;
        let sweep = move |t: f64| at(cap * (LAW_DEG_S[0] / cap * t).cos(), turn);
        (
            format!("across at {:.0} deg", turn.to_degrees()),
            Box::new(sweep) as Box<dyn Fn(f64) -> P>,
        )
    });
    let round = [1.0, -1.0].map(|way| {
        let sweep = move |t: f64| at(cap, way * LAW_DEG_S[1] / cap * t);
        (
            format!("round, {way}"),
            Box::new(sweep) as Box<dyn Fn(f64) -> P>,
        )
    });
    // three quarters of a period across: to the far cap, and back to level at full speed
    let end = 1.5 * std::f64::consts::PI * cap / LAW_DEG_S[0];
    for (path, sweep) in across.chain(round) {
        let stream: Vec<_> = (0..(end * STREAM_HZ) as u32)
            .map(|k| f64::from(k) / STREAM_HZ)
            .map(|t| (t, sweep(t)))
            .collect();
        for (what, _, spacing) in spacings() {
            let mut b = Bench::at(tape.ik, &stream[0].1);
            b.say(Some(tape.region()));
            b.play_at(&stream, spacing);
            assert!(b.eng.apply_cmd(EngineCmd::Stop));
            assert!(
                matches!(b.eng.mode, ControlMode::PoseBrake),
                "{path}, {what}: it was not moving"
            );
            let mut k = 0;
            let out = loop {
                let out = b.tick_after(spacing(k), BoardState::On);
                k += 1;
                if matches!(b.eng.mode, ControlMode::Hold { .. }) {
                    break out;
                }
                assert!(k < 800, "{path}, {what}: it does not stop");
            };
            certified_within_the_budget(&format!("{path}, {what}"), &b, &out);
        }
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
/// takes while the region stands. (The stream goes on twice as fast: at its own pace the filter keeps up along the chain too, on the same way.)
#[test]
fn a_region_ended_in_motion_leaves_the_chain() {
    let tape = Tape::load();
    let (before, after): (Vec<_>, Vec<_>) = tape.stream("a").into_iter().partition(|s| s.0 < 4.0);
    let after: Vec<_> = after
        .into_iter()
        .map(|(t, p)| ((t - 4.0) / 2.0, p))
        .collect();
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

/// A stream without a region takes over from a balance in full motion and goes over poses off the cone, along all six axes at once. Until it first stands
/// still the filter follows it with the crank gains, budget and speed of the cone it came from (`take_stream`): off the cone too the board reads within that
/// budget at every spacing it can show, every step is one the crank check proved, and no frame is a jump.
#[test]
fn a_stream_that_takes_over_in_motion_stays_within_the_budget_off_the_cone() {
    let tape = Tape::load();
    let times = |s: f64| (0..(s * STREAM_HZ) as u32).map(|k| f64::from(k) / STREAM_HZ);
    let swing: Vec<_> = times(0.6)
        .map(|t| (t, tape.tilted(16.0 * (4.0 * t).sin(), 0.0)))
        .collect();
    let level = tape.tilted(0.0, 0.0);
    let ways: [(&str, fn(f64, f64) -> f64); 2] = [
        ("smooth", |t, i| {
            (std::f64::consts::TAU * (0.6 + 0.13 * i) * t).sin()
        }),
        ("a jump every 0.1 s", |t, i| {
            let k = (10.0 * t).floor() + 1.0;
            2.0 * (k * (0.618_034 + 0.137 * i)).fract() - 1.0
        }),
    ];
    for (way, at) in ways {
        let stream: Vec<_> = times(3.0)
            .map(|t| {
                let room = [25.0, 25.0, 12.0, 9.0, 9.0, 9.0];
                let pose = std::array::from_fn(|i| level[i] + room[i] * at(t, i as f64));
                (t, pose)
            })
            .collect();
        for (spaced, _, spacing) in spacings() {
            let what = format!("{way}, {spaced}");
            let mut b = Bench::at(tape.ik, &level);
            b.say(Some(tape.region()));
            b.play_at(&swing, spacing);
            b.say(None);
            let (path, out) = b.play_at(&stream, spacing);
            within_the_budget(&what, &b, &out);
            assert!(
                path.iter().any(|(_, x)| tape.off_cone(x) > 20.0),
                "{what}: it stayed by the cone"
            );
        }
    }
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

/// Eight target patterns at the cap, `(name, azimuth in turns at time t)`. The law never jumps so; the filter meets each jump at its own full speed,
/// along a chord of the disk whose far end is the edge.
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
/// Tick spacings (s): the grid's, one uneven within the loop's pacing, and the same with stalls of 5 ms and of the longest the board can show.
const SPACINGS: [&[f64]; 3] = [
    &[DT],
    &[0.65e-3, 1.25e-3, 2.4e-3, 0.7e-3, 1.9e-3],
    &[
        1.25e-3, 0.65e-3, 5.0e-3, 1.25e-3, 25.0e-3, 0.65e-3, 1.25e-3, 2.4e-3, 0.7e-3,
    ],
];

/// Drives a balance toward the tilts `to` gives at every target's time, tick `k` `spacing(k)` (s) after the one before, without a target in the last
/// quarter of every second, so that it brakes at speed; and says how far it went from the cone (mm). Wherever the targets jump, it stays within the share
/// of the certificate's ball the tube aims in, within the crank budget, and no frame is a jump.
fn stays_on_the_cone(
    tape: &Tape,
    what: &str,
    spacing: impl Fn(usize) -> f64,
    to: impl Fn(f64) -> P,
) {
    let region = tape.region();
    let mut coords = Tube::new();
    coords.enter(&ZERO_POSE, Some(region));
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
            b.send(to(t));
        }
        out = Some(b.tick_after(spacing(k), BoardState::On));
        far = far.max(region.dist(&coords.coords(&b.eng.setpoint)));
    }
    println!("{what}: {far:.3} mm, {:.0} deg/s^2", b.peak);
    assert!(far <= AIM_MM, "{what}: {far:.3} mm off the cone");
    certified_within_the_budget(what, &b, &out.unwrap());
}

/// The filter driven round and across the very edge of the cone.
#[test]
fn eight_edge_patterns_stay_in_the_ball() {
    let tape = Tape::load();
    for (name, turns) in EDGES {
        for (n, spacings) in SPACINGS.iter().enumerate() {
            let spacing = |k: usize| spacings[k % spacings.len()];
            stays_on_the_cone(&tape, &format!("{name}, spacings {n}"), spacing, |t| {
                let (s, c) = (turns(t) * std::f64::consts::TAU).sin_cos();
                // (the lean at (roll, pitch) is at most their length, so this is the edge to 0.2 deg from inside)
                tape.tilted(tape.cap_deg * c, tape.cap_deg * s)
            });
        }
    }
}

/// Targets that jump anywhere on the edge (odd seeds) or in the cone, however often.
#[test]
fn targets_that_jump_anywhere_in_the_cone_stay_in_the_ball() {
    let tape = Tape::load();
    for hold in [0.05, 0.1, 0.15, 0.2, 0.3] {
        for seed in 1..=10u32 {
            let (spaced, _, spacing) = spacings()[seed as usize % 5];
            let what = format!("a jump every {hold} s, seed {seed}, {spaced}");
            stays_on_the_cone(&tape, &what, spacing, |t| {
                let k = (t / hold).floor() + 1000.0 * f64::from(seed);
                let inside = (k * 0.754_878).fract().sqrt();
                let lean = tape.cap_deg * if seed % 2 == 1 { 1.0 } else { inside };
                // (squared too: neighbours in time are not always the same turn apart)
                let turn = (k * 0.618_034 + k * k * 0.414_214).fract();
                let (s, c) = (turn * std::f64::consts::TAU).sin_cos();
                tape.tilted(lean * c, lean * s)
            });
        }
    }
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
    assert_eq!(tube.aim(&f, DT, &target), tube.coords(&target));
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

fn zz_search() {
    let tape = Tape::load();
    let level = tape.tilted(0.0, 0.0);
    std::panic::set_hook(Box::new(|_| {}));
    let mut fastest = 0.0f64;
    let mut worst: Vec<(f64, String)> = Vec::new();
    let mut ends: std::collections::BTreeMap<String, u32> = Default::default();
    for seed in zz_seeds() {
        let u = |n: u32| {
            let z = u64::from(seed) * 0x9E37_79B9_7F4A_7C15 ^ u64::from(n).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            let z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            let z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
        };
        let hold = [0.0, 0.0, 0.05, 0.1, 0.15][(u(90) * 5.0) as usize];
        let (dir, lean, rate, last) = (u(91) * std::f64::consts::TAU, 6.0 + 14.0 * u(92), 2.0 + 4.0 * u(93), 0.3 + 0.6 * u(94));
        let which = (u(95) * 5.0) as usize;
        let swing: Vec<_> = (0..(last * STREAM_HZ) as u32).map(|k| f64::from(k) / STREAM_HZ)
            .map(|t| { let l = lean * (rate * t).sin(); (t, tape.tilted(l * dir.cos(), l * dir.sin())) }).collect();
        let stream: Vec<_> = (0..(2.0 * STREAM_HZ) as u32).map(|k| f64::from(k) / STREAM_HZ).map(|t| {
            let room = [25.0, 25.0, 12.0, 9.0, 9.0, 9.0];
            let n = if hold > 0.0 { (t / hold).floor() as u32 } else { 0 };
            (t, std::array::from_fn(|i| level[i] + room[i] * if hold > 0.0 { 2.0 * u(100 + 10 * n + i as u32) - 1.0 }
                else { (std::f64::consts::TAU * ((0.3 + 1.3 * u(10 + i as u32)) * t + u(20 + i as u32))).sin() }))
        }).scan(level, |last, (t, p): (f64, P)| { if tape.ik.solve(&p, None, None).is_ok() { *last = p; } Some((t, *last)) }).collect();
        let (spaced, _, spacing) = spacings()[which];
        let what = format!("seed {seed}, hold {hold}, {spaced}");
        let mut b = Bench::at(tape.ik, &level);
        b.say(Some(tape.region()));
        b.play_at(&swing, spacing);
        b.say(None);
        b.peak = 0.0;
        let (mut stood, mut fast) = (false, 0.0f64);
        let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let (t0, mut next, mut out) = (b.t, 0, None);
            let mut k = 0;
            while next < stream.len() {
                let dt = spacing(k);
                while next < stream.len() && stream[next].0 <= b.t + dt - t0 { b.send(stream[next].1); next += 1; }
                let (was, q) = (b.eng.setpoint, b.q);
                out = Some(b.tick_after(dt, BoardState::On));
                k += 1;
                let turned = b.q.iter().zip(&q).map(|(a, b)| (a - b).abs().to_degrees() / dt).fold(0.0, f64::max);
                let _ = was;
                if !zz_limited() { stood = true; }
                if !stood { fast = fast.max(turned * dt); }
            }
            out.unwrap()
        }));
        fastest = fastest.max(fast);
        let end = match r {
            Ok(o) => format!("ran, short {} unverified {}", o.crank_shortfalls, o.crank_unverified),
            Err(e) => format!("stood {stood}, {spaced}, hold {hold}: {}", e.downcast_ref::<String>().map_or("?", |s| &s[..s.len().min(60)])),
        };
        *ends.entry(end).or_default() += 1;
        worst.push((b.peak, what));
    }
    worst.sort_by(|a, b| b.0.total_cmp(&a.0));
    for w in &worst[..12] { println!("{:.0} {}", w.0, w.1); }
    println!("longest step before it first stood: {fastest:.4} deg of {:.4}", sp2_core::tag_grid::V_G * filter_spacing_window(800.0).1);
    println!("over the budget: {}", worst.iter().filter(|w| w.0 > A_G).count());
    for (e, n) in ends { println!("{n} {e}"); }
}

fn zz_cone() {
    let tape = Tape::load();
    std::panic::set_hook(Box::new(|_| {}));
    let mut ends: std::collections::BTreeMap<String, u32> = Default::default();
    let (mut fastest, mut read) = ((0.0f64, 0u32), (0.0f64, 0u32));
    let mut late = 0.0;
    for seed in zz_seeds() {
        let u = |n: u32| {
            let z = u64::from(seed) * 0x9E37_79B9_7F4A_7C15 ^ u64::from(n).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            let z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            let z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
        };
        let hold = 0.03 * 12f64.powf(u(90));
        let edge = u(91) < 0.6;
        let (_, _, spacing) = spacings()[(u(95) * 5.0) as usize];
        let mut b = Bench::at(tape.ik, &tape.tilted(0.0, 0.0));
        b.say(Some(tape.region()));
        let (mut fast, mut out, mut sent, mut k, t0) = (0.0f64, None, -1.0, 0, b.t);
        let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            while b.t - t0 < 2.5 {
                let t = b.t - t0;
                if (t * STREAM_HZ).floor() > sent {
                    sent = (t * STREAM_HZ).floor();
                    let n = (t / hold).floor() as u32;
                    let lean = tape.cap_deg * if edge { 1.0 } else { u(200 + 2 * n).sqrt() };
                    let turn = u(201 + 2 * n) * std::f64::consts::TAU;
                    b.send(tape.tilted(lean * turn.cos(), lean * turn.sin()));
                }
                let (was, dt) = (b.q, spacing(k));
                out = Some(b.tick_after(dt, BoardState::On));
                k += 1;
                fast = b.q.iter().zip(&was).map(|(a, b)| (a - b).abs().to_degrees()).fold(fast, f64::max);
            }
            out.unwrap()
        }));
        if fast > fastest.0 { fastest = (fast, seed); }
        if b.peak > read.0 { read = (b.peak, seed); }
        late += fast;
        let end = match r {
            Ok(o) => format!("ran, short {} unverified {} exits {}{}", o.crank_shortfalls, o.crank_unverified, o.tube_exits, if o.tube_exits + o.crank_unverified > 0 { format!(", seed {seed}, hold {hold:.3}, edge {edge}, {}", spacings()[(u(95) * 5.0) as usize].0) } else { String::new() }),
            Err(e) => format!("seed {seed}, {}", e.downcast_ref::<String>().map_or("?", |s| &s[..s.len().min(60)])),
        };
        *ends.entry(end).or_default() += 1;
    }
    println!("in the cone: longest step {:.4} deg (seed {}), mean of the longest {:.3}, reading {:.0} (seed {})", fastest.0, fastest.1, late / zz_seeds().count() as f64, read.0, read.1);
    for (e, n) in ends { println!("{n} {e}"); }
}
/// ZZ=from,count
fn zz_seeds() -> std::ops::Range<u32> {
    let z = std::env::var("ZZ").unwrap();
    let (from, n) = z.split_once(',').unwrap();
    let from: u32 = from.parse().unwrap();
    from..from + n.parse::<u32>().unwrap()
}
fn zz_limited() -> bool {
    sp2_core::engine::crank_check::LIMITED.load(std::sync::atomic::Ordering::Relaxed)
}
#[test]
fn zz_run_cone() {
    if std::env::var("ZZ").is_ok() {
        zz_cone();
    }
}
#[test]
fn zz_run_takeover() {
    if std::env::var("ZZ").is_ok() {
        zz_search();
    }
}
