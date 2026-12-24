//! The filter stays inside the error ball of what the host certified (max-physical-lab/stewart-platform-2-0#1539, #1542).
//!
//! The host certifies the straight chord between two consecutive stream targets, with the certificate's error ball around it (`space/error.py:36`:
//! `|dc| + RHO angle <= E_MM`). The filter's path between two certified poses used to be *assumed* inside that ball. It left it twice: aimed at the
//! latest target it cut the corner where the stream turns (15.2 mm on the real rig's rays), and a brake on a stale stream stopped each axis on its
//! own (13.6 mm). `Tube` aims the filter along the chain of certified targets and counts every tick it stands outside; the brake takes the axes
//! down together. These tests drive the filter through the same stream the harness of #1539 used (120 Hz sample-and-hold of a path with a corner), on
//! the toy rig, and read the tube's own count and the distance from the host's polyline.
#![allow(clippy::unwrap_used)]

use sp2_core::LEGS;
use sp2_core::engine::modes::ControlMode;
use sp2_core::engine::tube::{E_MM, Tube, ball_dist, dist_to_segment};
use sp2_core::engine::{
    ControlEngine, EngineCmd, PoseFilter, StatusSnapshot, TickInput, TickOutput, TiltRegion,
};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::tag_grid::filter_spacing_window;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

mod common;
use common::symmetric_ik;

type P = [f64; LEGS];
const DT: f64 = 1.0 / 800.0;
/// The host's stream rate, and the seconds its target takes along each leg of the path: slow (the real rays' pace) and fast (the filter is still
/// carrying speed across the corner when the chord turns, which is what the tube's turn gate bounds).
const STREAM_HZ: f64 = 120.0;
const LEG_S: f64 = 0.6;
const FAST_LEG_S: f64 = 0.15;

fn lerp(a: &P, b: &P, s: f64) -> P {
    std::array::from_fn(|i| a[i] + s * (b[i] - a[i]))
}

/// The path at time `t`: from `home` toward `end` for half a leg, then from that midpoint toward `end2` (the corner).
fn path(t: f64, leg_s: f64, home: &P, end: &P, end2: &P) -> P {
    let t1 = 0.5 * leg_s;
    if t <= t1 {
        lerp(home, end, t / leg_s)
    } else {
        lerp(&lerp(home, end, 0.5), end2, ((t - t1) / leg_s).min(1.0))
    }
}

/// Corners on the toy rig: the stream turns at the midpoint of `home -> end` toward `end2`. Mixed axes and angles, from a gentle turn to a reversal.
fn corners() -> Vec<(P, P)> {
    let a = [10.0, 0.0, 0.0, 0.0, 0.0, 0.0];
    let b = [0.0, 10.0, 0.0, 0.0, 0.0, 0.0];
    let c = [0.0, 0.0, 12.0, 0.0, 0.0, 0.0];
    let d = [8.0, -6.0, 6.0, 3.0, -2.0, 4.0];
    let e = [-8.0, 6.0, -4.0, -3.0, 2.0, -4.0];
    let f = [0.0, 0.0, 0.0, 4.0, 4.0, 0.0];
    let g = [0.0, 0.0, 0.0, -4.0, 0.0, 5.0];
    vec![
        (a, b),
        (a, c),
        (b, a),
        (c, a),
        (d, e),
        (d, b),
        (a, d),
        (f, g),
        (f, a),
        (c, d),
    ]
}

/// What a run of the filter came to.
struct Run {
    /// The ticks the tube saw the filter outside `E_MM` of the chain.
    exits: u64,
    /// The farthest the filter was from the host's polyline (ball metric, mm).
    worst: f64,
    /// The filter left the toy rig's reach (the scenario is out of the rig's range, not a result).
    left: u32,
}

fn polyline_dist(x: &P, pl: &[P]) -> f64 {
    pl.windows(2)
        .map(|w| dist_to_segment(x, &w[0], &w[1]))
        .fold(f64::INFINITY, f64::min)
}

fn filter() -> PoseFilter {
    let (lo, hi) = filter_spacing_window(800.0);
    PoseFilter::with_spacing_window(lo, hi)
}

/// Streams the corner `home -> mid -> end2` at 120 Hz; `use_tube` false aims the filter at the latest target, as before #1539.
fn fly_corner(ik: &CrankIK, leg_s: f64, end: &P, end2: &P, use_tube: bool) -> Run {
    let home = ZERO_POSE;
    let mut f = filter();
    f.reset(home);
    let mut tube = Tube::new();
    tube.reset(&home);
    let polyline = [home, lerp(&home, end, 0.5), *end2];
    let mut worst = 0.0f64;
    let mut left = 0;
    for k in 0..1800usize {
        let t = (k as f64 + 1.0) * DT;
        let tg = path((t * STREAM_HZ).floor() / STREAM_HZ, leg_s, &home, end, end2);
        let aim = if use_tube { tube.aim(&f, DT, &tg) } else { tg };
        let x = f.step_with(&aim, DT, ik);
        if ik.reach(&x, None, None).1.iter().any(|ok| !ok) {
            left += 1;
        }
        tube.observe(&x);
        worst = worst.max(polyline_dist(&x, &polyline));
    }
    Run {
        exits: tube.exits(),
        worst,
        left,
    }
}

/// The corners must be sharp enough to mean something: aimed at the latest target the filter leaves the ball on some of them, at either pace.
#[test]
fn the_corners_are_sharp_enough_to_leave_the_ball_without_the_tube() {
    let ik = symmetric_ik();
    for leg_s in [LEG_S, FAST_LEG_S] {
        let out: Vec<_> = corners()
            .iter()
            .map(|(e, e2)| fly_corner(&ik, leg_s, e, e2, false))
            .collect();
        assert!(out.iter().all(|r| r.left == 0));
        let exiting = out.iter().filter(|r| r.exits > 0).count();
        assert!(
            exiting >= 3,
            "leg {leg_s} s: only {exiting} of {} corners leave the ball without the tube: {:?}",
            out.len(),
            out.iter().map(|r| (r.exits, r.worst)).collect::<Vec<_>>()
        );
    }
}

/// With the tube the filter stays inside the certificate's ball on every corner, by the tube's own count and by the distance from the host's
/// polyline, at the pace of the real rays and at one where the filter still carries speed across the corner when the chord turns (the turn gate).
#[test]
fn corner_streams_stay_inside_the_ball() {
    let ik = symmetric_ik();
    for leg_s in [LEG_S, FAST_LEG_S] {
        for (n, (e, e2)) in corners().iter().enumerate() {
            let r = fly_corner(&ik, leg_s, e, e2, true);
            assert_eq!(r.left, 0, "leg {leg_s} s, corner {n} left the rig's reach");
            assert_eq!(
                r.exits, 0,
                "leg {leg_s} s, corner {n}: {} ticks outside the tube",
                r.exits
            );
            assert!(
                r.worst <= E_MM,
                "leg {leg_s} s, corner {n}: {:.3} mm from the host's polyline (ball {E_MM})",
                r.worst
            );
        }
    }
}

/// Stops a stale stream: the host's end held (one certified chord), the stream goes quiet at `frac` of the way, and the engine brakes.
fn fly_stale(ik: &CrankIK, end: &P, frac: f64, use_tube: bool) -> (f64, u64, f64) {
    let home = ZERO_POSE;
    let mut f = filter();
    f.reset(home);
    let mut tube = Tube::new();
    tube.reset(&home);
    let d: P = std::array::from_fn(|i| end[i] - home[i]);
    let dd: f64 = d.iter().map(|v| v * v).sum();
    let mut braking = false;
    let mut worst = 0.0f64;
    for _ in 0..4000usize {
        let x = if braking {
            f.brake(DT).0
        } else {
            let aim = if use_tube {
                tube.aim(&f, DT, end)
            } else {
                *end
            };
            let x = f.step_with(&aim, DT, ik);
            let s: f64 = (0..LEGS).map(|i| (x[i] - home[i]) * d[i]).sum::<f64>() / dd;
            braking = s >= frac;
            x
        };
        tube.observe(&x);
        worst = worst.max(dist_to_segment(&x, &home, end));
    }
    let rest = polyline_dist(&f.x, &[home, *end]);
    (worst, tube.exits(), rest)
}

/// A stale stream stopped at 25, 50, 75 % of a chord stays on the chord (#1542): the axes brake together, so the stop is on the segment the host
/// certified (0.000 mm on the real rig's 312 rays; the toy rig's bound is the arithmetic's residue).
#[test]
fn a_brake_on_a_stale_stream_stays_on_the_chord() {
    let ik = symmetric_ik();
    let ends = [
        [8.0, -6.0, 6.0, 3.0, -2.0, 4.0],
        [-10.0, 4.0, -5.0, 0.0, 4.0, -3.0],
        [0.0, 0.0, 12.0, 4.0, 4.0, 0.0],
        [10.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    ];
    for end in &ends {
        for frac in [0.25, 0.5, 0.75] {
            let (worst, exits, rest) = fly_stale(&ik, end, frac, true);
            assert_eq!(exits, 0, "end {end:?} at {frac}: {exits} ticks outside");
            assert!(
                worst <= 0.01,
                "end {end:?} at {frac}: {worst:.4} mm off the chord"
            );
            assert!(rest <= 0.01, "stopped {rest:.4} mm off the chord");
        }
    }
}

/// A straight stream is aimed exactly as without the tube: the tube's aim is the latest target on every tick, so the filter's path is bit for bit
/// what it was (the chain of a line is the line).
#[test]
fn a_straight_stream_is_aimed_at_its_latest_target() {
    let ik = symmetric_ik();
    let end = [8.0, -6.0, 6.0, 3.0, -2.0, 4.0];
    let home = ZERO_POSE;
    let (mut with, mut without) = (filter(), filter());
    with.reset(home);
    without.reset(home);
    let mut tube = Tube::new();
    tube.reset(&home);
    for k in 0..1600usize {
        let t = (k as f64 + 1.0) * DT;
        let tg = lerp(
            &home,
            &end,
            ((t * STREAM_HZ).floor() / STREAM_HZ / 1.0).min(1.0),
        );
        let aim = tube.aim(&with, DT, &tg);
        assert_eq!(
            aim, tg,
            "tick {k}: the tube aimed away from the latest target"
        );
        let a = with.step_with(&aim, DT, &ik);
        let b = without.step_with(&tg, DT, &ik);
        assert_eq!(a, b, "tick {k}: the filter's path differs");
        tube.observe(&a);
    }
    assert_eq!(tube.exits(), 0);
}

/// The tube's count: a pose within the ball of the chain is no exit, one beyond it is, a run of such ticks is one streak (told once).
#[test]
fn the_tube_counts_ticks_outside_and_tells_each_excursion_once() {
    let mut tube = Tube::new();
    let o = ZERO_POSE;
    tube.reset(&o);
    let f = filter();
    let end = [20.0, 0.0, 0.0, 0.0, 0.0, 0.0];
    let _ = tube.aim(&f, DT, &end);
    assert!(
        tube.observe(&[10.0, 0.5 * E_MM, 0.0, 0.0, 0.0, 0.0])
            .is_none()
    );
    assert_eq!(tube.exits(), 0);
    let off = [10.0, 2.0 * E_MM, 0.0, 0.0, 0.0, 0.0];
    let first = tube.observe(&off).unwrap();
    assert!(first.dist > E_MM && (first.dist - 2.0 * E_MM).abs() < 1e-9);
    assert_eq!(first.pose, off);
    assert!(
        tube.observe(&off).is_none(),
        "the same excursion is told twice"
    );
    assert_eq!((tube.exits(), tube.streaks()), (2, 1));
    assert!(tube.observe(&[10.0, 0.0, 0.0, 0.0, 0.0, 0.0]).is_none());
    assert!(tube.observe(&off).is_some(), "a new excursion is told");
    assert_eq!((tube.exits(), tube.streaks()), (3, 2));
    // the angles count RHO mm per rad: 1 deg is 2.618 mm, outside the ball alone (after a tick inside: an excursion is told at its first tick)
    assert!(tube.observe(&[10.0, 0.0, 0.0, 0.0, 0.0, 0.0]).is_none());
    assert!(tube.observe(&[10.0, 0.0, 0.0, 1.0, 0.0, 0.0]).is_some());
}

// ---- through the engine ----

fn make_status(seq: u16, state: BoardState, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [if state == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        }; LEGS],
        clearable: true,
        now_s: t,
        off_s: 0.0,
        t_s: [t; LEGS],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: seq,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

/// The engine's own stream (the daemon's `SetPoseTarget`) follows a corner inside the ball: `tube_exits` stays 0 from the first tick to the last
/// while the plate really moves (the wiring: the engine aims through the tube and observes every tick).
#[test]
fn the_engine_follows_a_corner_inside_the_tube() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 64);
    let mut t = 0.0;
    let mut seq = 0u16;
    let mut q = q0;
    for state in [
        BoardState::Off,
        BoardState::Off,
        BoardState::On,
        BoardState::On,
    ] {
        t += DT;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(seq, state, t, q)),
            emergency_stop: false,
        });
        seq += 1;
        if let Some(sent) = out.send_q {
            q = sent;
        }
    }
    let (end, end2) = (
        [8.0, -6.0, 6.0, 3.0, -2.0, 4.0],
        [-8.0, 6.0, -4.0, -3.0, 2.0, -4.0],
    );
    let mut last = None;
    let mut moved = 0.0f64;
    for k in 0..1800usize {
        t += DT;
        let ts = ((k as f64 + 1.0) * DT * STREAM_HZ).floor() / STREAM_HZ;
        let pose = path(ts, LEG_S, &ZERO_POSE, &end, &end2);
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose,
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(seq, BoardState::On, t, q)),
            emergency_stop: false,
        });
        seq += 1;
        assert!(
            out.tripped.is_none(),
            "tripped at tick {k}: {:?}",
            out.tripped
        );
        if let Some(sent) = out.send_q {
            q = sent;
        }
        moved = moved.max(eng.setpoint[0].abs());
        last = Some(out);
    }
    let out = last.unwrap();
    assert!(moved > 1.0, "the plate did not move ({moved} mm)");
    assert_eq!(
        out.tube_exits, 0,
        "{} ticks outside the tube",
        out.tube_exits
    );
    assert_eq!(out.tube_streaks, 0);
}

/// The turn gate: a chord that passes the chain within the chord radius is still not taken while the filter carries speed across it that it
/// cannot shed before it gets there (`Tube::turn_ok`): the filter is aimed at the vertex it can reach on the chain instead, and at rest the same
/// chord is taken.
#[test]
fn a_chord_is_not_taken_while_the_filter_carries_speed_across_it() {
    let (p1, p2) = (
        [10.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        [20.0, 0.5, 0.0, 0.0, 0.0, 0.0],
    );
    let chain = |v: P| {
        let mut f = filter();
        f.reset(ZERO_POSE);
        f.v = v;
        let mut tube = Tube::new();
        tube.reset(&ZERO_POSE);
        let _ = tube.aim(&f, DT, &p1);
        tube.aim(&f, DT, &p2)
    };
    // 0.5 mm across 20 mm: p1 is 0.25 mm from the chord home -> p2, inside the chord radius
    assert_eq!(chain([0.0; LEGS]), p2, "at rest the chord is taken");
    assert_eq!(
        chain([0.0, 40.0, 0.0, 0.0, 0.0, 0.0]),
        p1,
        "40 mm/s across the chord: the corner is kept as the aim"
    );
}

/// A hand that turns back on its own line: up to an apex and down again, `over` mm past where the filter turns. Both branches pass through the
/// filter's pose, so the chain must let go of the branch already taken: held to it, the filter stands still until `CHAIN_CAP` targets push the apex
/// out, and then jumps. The rates are what the host sends (its runner forwards at up to 200 Hz).
#[test]
fn a_stream_that_reverses_on_its_own_line_is_followed_without_a_stall() {
    let ik = symmetric_ik();
    for axis in 0..LEGS {
        for amp in [4.0, 8.0] {
            for hz in [0.5, 1.0, 2.0] {
                for rate in [60.0, 120.0, 200.0] {
                    let mut f = filter();
                    f.reset(ZERO_POSE);
                    let mut tube = Tube::new();
                    tube.reset(&ZERO_POSE);
                    let (mut held, mut longest) = (0u32, 0u32);
                    for k in 0..3200usize {
                        let t = ((k as f64 + 1.0) * DT * rate).floor() / rate;
                        let mut tg = ZERO_POSE;
                        tg[axis] = amp * (std::f64::consts::TAU * hz * t).sin();
                        let before = f.x;
                        let aim = tube.aim(&f, DT, &tg);
                        let x = f.step_with(&aim, DT, &ik);
                        tube.observe(&x);
                        let still = (x[axis] - before[axis]).abs() < 1e-6;
                        held = if still && (tg[axis] - x[axis]).abs() > 1.0 {
                            held + 1
                        } else {
                            0
                        };
                        longest = longest.max(held);
                    }
                    let case = format!("axis {axis}, {amp} at {hz} Hz, targets at {rate} Hz");
                    assert!(
                        longest <= 8,
                        "{case}: stood still {longest} ticks, over 1 from its target"
                    );
                    assert_eq!(tube.overflow(), 0, "{case}: the chain filled up");
                    assert_eq!(tube.exits(), 0, "{case}: left the tube");
                }
            }
        }
    }
}

/// The same turn with every axis moving, and with the way back beside the way out instead of on it: the axes share one budget and the filter
/// carries speed across the chain, so the branch it lets go of must be one it can leave without leaving the host's polyline.
#[test]
fn a_reversal_of_all_axes_stays_on_the_certified_line_without_a_stall() {
    let ik = symmetric_ik();
    let ways = [
        [6.0, -5.0, 6.0, 3.0, -2.0, 3.0],
        [-3.0, 7.0, 2.0, -2.0, 3.0, 1.0],
        [7.0, 7.0, 7.0, 0.0, 0.0, 0.0],
    ];
    let beside = [1.0, 0.8, -1.0, -0.4, 0.3, 0.5];
    for (n, way) in ways.iter().enumerate() {
        for off in [0.0, 1.0] {
            for hz in [0.5, 1.0, 2.0] {
                for rate in [60.0, 200.0] {
                    let mut f = filter();
                    f.reset(ZERO_POSE);
                    let mut tube = Tube::new();
                    tube.reset(&ZERO_POSE);
                    let mut line = vec![ZERO_POSE; 2];
                    let (mut held, mut longest, mut worst) = (0u32, 0u32, 0.0f64);
                    for k in 0..2400usize {
                        let t = ((k as f64 + 1.0) * DT * rate).floor() / rate;
                        let th = std::f64::consts::TAU * hz * t;
                        let tg: P = std::array::from_fn(|i| {
                            way[i] * th.sin() + off * beside[i] * (1.37 * th).sin()
                        });
                        if line.last() != Some(&tg) {
                            line.push(tg);
                        }
                        let before = f.x;
                        let aim = tube.aim(&f, DT, &tg);
                        let x = f.step_with(&aim, DT, &ik);
                        tube.observe(&x);
                        worst = worst.max(polyline_dist(&x, &line));
                        let still = ball_dist(&x, &before) < 1e-6;
                        held = if still && ball_dist(&tg, &x) > 1.5 {
                            held + 1
                        } else {
                            0
                        };
                        longest = longest.max(held);
                    }
                    let case = format!("way {n}, beside {off}, {hz} Hz, targets at {rate} Hz");
                    assert!(longest <= 8, "{case}: stood still {longest} ticks");
                    assert!(worst <= E_MM, "{case}: {worst:.3} mm from the host's line");
                    assert_eq!(tube.overflow(), 0, "{case}: the chain filled up");
                    assert_eq!(tube.exits(), 0, "{case}: left the tube");
                }
            }
        }
    }
}

// ---- the balance: a certified region, not only a chain ----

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
/// every pose it is sent to lies on the certified cone. (Aimed along the chain it fell behind by more every second, 0.7 s after seven.)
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
/// which trips the engine, reads every tick) and never outside what is certified.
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

/// A region ends with the stream it was said for: after a hold, after a second with no target, and at the next stream's own word, a stream is followed
/// as one no region was ever said for.
#[test]
fn a_region_does_not_outlive_its_stream() {
    let tape = Tape::load();
    let stream: Vec<_> = tape.stream("a").into_iter().filter(|s| s.0 < 3.0).collect();
    let level = stream[0].1;
    // what ends the balance before, and how many ticks pass until the next stream
    let ends: [End; 3] = [
        ("a hold", |b| assert!(b.eng.apply_cmd(EngineCmd::Hold))),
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

/// The targets that press hardest on the region's edge, `(name, azimuth in turns at time t)`: every one is at the cap. The law never jumps so; the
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

/// The region is tested at three points of the filter's way (where it is, where it would stop, the target); this is what the rest of the way comes to.
/// The filter is driven round and across the very edge of the cone, at uneven spacings, and left without a target every second so that it brakes at
/// speed: it never stands farther from the certified cone than the certificate's ball, and the tube counts no exit.
#[test]
fn the_way_between_stays_in_the_ball_at_the_edge_of_the_cone() {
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
    assert_eq!(tube.aim(&f, DT, &target), tube.coords(&target));
    let far = tape.tilted(-9.0, 12.0);
    assert!(tube.observe(&far).is_none(), "a certified pose is no exit");
    let mut off = far;
    off[1] += 1.2 * E_MM;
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
    assert!(tube.observe(&far).is_some(), "the region is not in force");
    tube.certify(Some(tape.region()));
    assert!(tube.observe(&far).is_none(), "the same stream said again");
    assert_eq!(tube.exits(), 3);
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
