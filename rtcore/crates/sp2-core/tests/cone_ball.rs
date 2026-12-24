//! A balance goes to its newest target anywhere in the certified cone (`engine/region.rs`), and stays within the certificate's ball of the cone wherever the
//! targets jump and however the ticks are spaced (`PoseFilter::straight_stop`).
#![allow(clippy::unwrap_used)]

use sp2_core::engine::tube::{AIM_MM, Tube};
use sp2_core::kin::ZERO_POSE;
use sp2_core::tag_grid::filter_spacing_window;
use sp2_core::wire::BoardState;

mod common;
#[path = "common/cone_bench.rs"]
mod cone_bench;
use common::draws;
use cone_bench::{Bench, DT, P, STREAM_HZ, Tape, certified_within_the_budget, spacings};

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

/// Drives a balance from the tilt `from` toward the tilts `to` gives at every target's time, tick `k` `spacing(k)` (s) after the one before, without a target in the last
/// quarter of every second, so that it brakes at speed; and says how far it went from the cone (mm). Wherever the targets jump, it stays within the share
/// of the certificate's ball the tube aims in, within the crank budget, and no frame is a jump.
fn stays_on_the_cone(
    tape: &Tape,
    what: &str,
    from: P,
    mut spacing: impl FnMut(usize) -> f64,
    mut to: impl FnMut(f64) -> P,
) {
    let region = tape.region();
    let mut coords = Tube::new();
    coords.enter(&ZERO_POSE, Some(region));
    let mut b = Bench::at(tape.ik, &from);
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
    let level = tape.tilted(0.0, 0.0);
    for (name, turns) in EDGES {
        for (n, spacings) in SPACINGS.iter().enumerate() {
            let spacing = |k: usize| spacings[k % spacings.len()];
            let what = format!("{name}, spacings {n}");
            stays_on_the_cone(&tape, &what, level, spacing, |t| {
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
            stays_on_the_cone(&tape, &what, tape.tilted(0.0, 0.0), spacing, |t| {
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

/// Targets that jump at any time to anywhere in the cone, most of them to its edge, with every tick spacing, or one in ten, drawn on its own from all the
/// board can show: a stop planned at one spacing is taken at others.
#[test]
fn targets_that_jump_at_spacings_drawn_at_random_stay_in_the_ball() {
    let tape = Tape::load();
    let (least, longest) = filter_spacing_window(800.0);
    let level = tape.tilted(0.0, 0.0);
    for seed in 0..60 {
        let mut draw = draws(2 * seed);
        let (mut next, mut target) = (0.0, level);
        let to = |t: f64| {
            if t >= next {
                next = t + 0.02 + 0.28 * draw();
                let out = if draw() < 0.7 { 1.0 } else { draw().sqrt() };
                target = tape.leaned(out * tape.cap_deg, draw());
            }
            target
        };
        let mut draw = draws(2 * seed + 1);
        let spacing = |_| {
            let any = least * (longest / least).powf(draw());
            if seed % 2 == 0 || draw() < 0.1 {
                any
            } else {
                DT
            }
        };
        stays_on_the_cone(&tape, &format!("seed {seed}"), level, spacing, to);
    }
}

/// The stream that a search climbing to the farthest pose found: a brake that would end in the ball in steps of 1.25 ms ended out of it in the 25 ms the next
/// tick took, and the plate went 3.5 mm off the cone.
#[test]
fn the_stream_that_once_left_the_ball_stays_in_it() {
    /// When each target comes (s), its lean as a share of the cap, and its azimuth (rad).
    const TARGETS: [(f64, f64, f64); 4] = [
        (0.0, 0.8353, 2.7615),
        (0.1319, 0.9998, 2.2714),
        (0.3102, 0.8795, 3.2723),
        (0.342, 1.0, 1.9614),
    ];
    const SPACINGS_US: [u32; 55] = [
        14926, 3580, 1875, 10370, 1538, 3447, 16372, 1965, 3599, 1025, 9788, 7333, 10263, 2497,
        3162, 8163, 23966, 9680, 1233, 2316, 9328, 20054, 3427, 7628, 829, 6304, 6067, 1786, 17326,
        8744, 631, 1026, 6486, 18600, 13665, 2703, 3518, 23313, 9024, 2052, 6675, 970, 17256, 3533,
        17411, 2639, 24982, 3650, 1817, 4844, 1231, 9707, 1986, 5199, 1887,
    ];
    let tape = Tape::load();
    let spacing = |k: usize| SPACINGS_US.get(k).map_or(DT, |&us| f64::from(us) * 1e-6);
    stays_on_the_cone(
        &tape,
        "found",
        tape.tilted(-10.8823, -1.3802),
        spacing,
        |t| {
            let (_, lean, turn) = *TARGETS.iter().rfind(|(from, ..)| *from <= t).unwrap();
            let (s, c) = turn.sin_cos();
            tape.tilted(tape.cap_deg * lean * c, tape.cap_deg * lean * s)
        },
    );
}
