//! The pose filter never passes the target it is approaching, however many axes move at once, and neither does a brake started at any tick of the
//! approach (max-physical-lab/stewart-platform-2-0#1494).
//!
//! The targets are the ones `host/safety/wallgate.py` walked against the wall; nothing downstream checks the 1.5 mm margins of what the filter
//! sends (`command_pose` only checks geometric reach). The invariant is therefore the filter's own: it plans its stopping envelope under the
//! acceleration the crank budget allows the moving axes, and a brake sheds under that same limit, so what it can shed is what it planned to.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use sp2_core::LEGS;
use sp2_core::engine::PoseFilter;

const DT: f64 = 1.0 / 800.0;
/// Floating-point dust of the arithmetic; the faults this file looks for are millimetres: +3.49, +8.65 and +5.93 mm, +0.64 deg (#1494).
const DUST: f64 = 1e-9;

/// How far past `target` (in its direction of travel, from 0) the pose of an axis is; negative short of it.
fn past(x: f64, target: f64) -> f64 {
    (x - target) * target.signum()
}

/// The largest excess over each axis's target, over a step-only approach and over a brake started after every step of it.
fn worst(target: [f64; LEGS], ticks: usize) -> (f64, f64) {
    let mut f = PoseFilter::new();
    let (mut by_step, mut by_brake) = (f64::MIN, f64::MIN);
    for _ in 0..ticks {
        let x = f.step(&target, DT);
        for i in 0..LEGS {
            if target[i] != 0.0 {
                by_step = by_step.max(past(x[i], target[i]));
            }
        }
        let mut b = f;
        for _ in 0..4000 {
            let (x, stopped) = b.brake(DT);
            for i in 0..LEGS {
                if target[i] != 0.0 {
                    by_brake = by_brake.max(past(x[i], target[i]));
                }
            }
            if stopped {
                break;
            }
        }
    }
    (by_step, by_brake)
}

/// Each shape at amplitudes from a fraction of a millimetre to the full travel, up to speeds where the acceleration limit binds for most of the move.
fn cases() -> Vec<(String, [f64; LEGS])> {
    let mut out = Vec::new();
    for (name, shape) in shapes() {
        for amp in [0.1, 0.25, 0.5, 1.0, 2.5] {
            out.push((format!("{name} x{amp}"), shape.map(|v| v * amp)));
        }
    }
    out
}

fn shapes() -> Vec<(&'static str, [f64; LEGS])> {
    vec![
        ("z 20 mm", [0.0, 0.0, 20.0, 0.0, 0.0, 0.0]),
        ("roll 5 deg", [0.0, 0.0, 0.0, 5.0, 0.0, 0.0]),
        ("roll+pitch 5 deg", [0.0, 0.0, 0.0, 5.0, 5.0, 0.0]),
        ("xyz 2 mm", [2.0, 2.0, 2.0, 0.0, 0.0, 0.0]),
        ("xyz 20 mm", [20.0, 20.0, 20.0, 0.0, 0.0, 0.0]),
        ("six axes 2", [2.0; LEGS]),
        ("six axes 20", [20.0; LEGS]),
        ("mixed signs", [20.0, -20.0, 10.0, -5.0, 3.0, 5.0]),
        ("one linear, one angular", [-20.0, 0.0, 0.0, 0.0, 5.0, 0.0]),
    ]
}

/// Every case that passed its target, with by how much, for one message: the worst of them says whether it is dust or millimetres.
fn offenders(pick: impl Fn((f64, f64)) -> f64) -> Vec<String> {
    cases()
        .into_iter()
        .filter_map(|(name, target)| {
            let by = pick(worst(target, 800));
            (by > DUST).then(|| format!("{name}: +{by:.4}"))
        })
        .collect()
}

#[test]
fn a_multi_axis_approach_never_passes_its_target() {
    let bad = offenders(|w| w.0);
    assert!(bad.is_empty(), "the filter passed its target: {bad:#?}");
}

#[test]
fn a_brake_started_at_any_tick_of_the_approach_never_passes_the_target() {
    let bad = offenders(|w| w.1);
    assert!(bad.is_empty(), "a brake passed the target: {bad:#?}");
}

#[test]
fn a_stream_that_keeps_moving_its_target_never_passes_the_last_one_when_it_stops() {
    // A target that steps every 6.7 ms (a 150 Hz stream) along a path on all six axes, then the stream stops and the filter brakes: the last target it
    // was sent is the one it must not pass, whichever tick the stream stops on.
    for stop in 40..400 {
        let mut f = PoseFilter::new();
        let mut last = [0.0; LEGS];
        for k in 0..stop {
            let s = (k / 5 + 1) as f64;
            last = [0.15 * s, -0.1 * s, 0.1 * s, 0.03 * s, 0.02 * s, -0.01 * s];
            f.step(&last, DT);
        }
        let mut peak = [f64::MIN; LEGS];
        for _ in 0..4000 {
            let (x, stopped) = f.brake(DT);
            for i in 0..LEGS {
                peak[i] = peak[i].max(past(x[i], last[i]));
            }
            if stopped {
                break;
            }
        }
        for (i, p) in peak.iter().enumerate() {
            assert!(
                *p <= DUST,
                "stream stopped at tick {stop}: axis {i} passed its last target by {p}"
            );
        }
    }
}
