//! A balance is certified as a region, the whole tilt cone about the ball's pivot, not only as a chain of targets (`engine/region.rs`, #1888): the filter
//! follows it at once, and the region ends with its stream, or 1 s after its last target expired even if the same balance goes on. On two REAL balance
//! streams and eight patterns at the edge of the cone.
#![allow(clippy::unwrap_used)]

use sp2_core::engine::modes::ControlMode;
use sp2_core::engine::tube::{E_MM, Tube, ball_dist};
use sp2_core::kin::ZERO_POSE;
use sp2_core::wire::BoardState;

mod common;
use common::cone::{Bench, DT, P, SAME_POSE_MM, Tape};
use common::{filter, lerp};

/// The host's stream rate.
const STREAM_HZ: f64 = 120.0;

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
