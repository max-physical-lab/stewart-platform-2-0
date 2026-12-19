//! The pose filter never passes the target it is approaching, however many axes move at once, and neither does a brake started at any tick of the
//! approach (max-physical-lab/stewart-platform-2-0#1494).
//!
//! The targets are the ones `host/safety/wallgate.py` walked against the wall; nothing downstream checks the 1.5 mm margins of what the filter
//! sends (`command_pose` only checks geometric reach). The invariant is therefore the filter's own: it plans its stopping envelope under the
//! acceleration the crank budget allows the moving axes, and a brake sheds under that same limit, so what it can shed is what it planned to.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use sp2_core::LEGS;
use sp2_core::engine::PoseFilter;
use sp2_core::tag_grid::filter_spacing_window;

const DT: f64 = 1.0 / 800.0;
/// What is not an overshoot: the arithmetic's own residue of a stop (every sweep here ends within 1e-9 of its target: B* leaves no standoff to
/// hide a larger one); the faults this file looks for are millimetres: +3.49, +8.65 and +5.93 mm, +0.64 deg (#1494).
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
            (by > DUST).then(|| format!("{name}: +{by:.3e}"))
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

/// Another axis (or several) is given its target while z is already braking toward its own, at every tick of z's approach: z's stop was planned
/// under a deceleration that the newcomers must not take back (#1495). The first tick is swept from the start to well past z's arrival.
#[test]
fn an_axis_that_starts_during_another_axes_stop_does_not_take_its_deceleration() {
    let joiners: [(&str, [f64; LEGS]); 5] = [
        ("roll", [0.0, 0.0, 0.0, 5.0, 0.0, 0.0]),
        ("roll, pitch, yaw", [0.0, 0.0, 0.0, 5.0, 5.0, 5.0]),
        ("x, y", [20.0, 20.0, 0.0, 0.0, 0.0, 0.0]),
        ("x, y, roll", [20.0, 20.0, 0.0, 5.0, 0.0, 0.0]),
        ("x, y, roll, pitch, yaw", [20.0, -20.0, 0.0, 5.0, -5.0, 5.0]),
    ];
    let mut bad = Vec::new();
    for (name, join) in joiners {
        for at in 1..200usize {
            let mut f = PoseFilter::new();
            let mut tgt = [f64::NAN; LEGS];
            tgt[2] = 20.0;
            let mut worst = f64::MIN;
            for k in 0..600 {
                if k == at {
                    for i in 0..LEGS {
                        if join[i] != 0.0 {
                            tgt[i] = join[i];
                        }
                    }
                }
                let x = f.step(&tgt, DT);
                for i in 0..LEGS {
                    if tgt[i].is_finite() && tgt[i] != 0.0 {
                        worst = worst.max(past(x[i], tgt[i]));
                    }
                }
            }
            if worst > DUST {
                bad.push(format!("{name} at tick {at}: +{worst:.3e}"));
            }
            assert_eq!(
                f.shortfalls(),
                0,
                "{name} at tick {at}: an axis was allowed less than its planned stop owed"
            );
        }
    }
    assert!(
        bad.is_empty(),
        "{} joins passed a target; worst few: {:#?}",
        bad.len(),
        &bad[..bad.len().min(6)]
    );
}

/// The spacings of a stream whose spacing is anywhere in a window of ratio `rho` (declared to the filter): a rise to the top of the window on one
/// tick, a fall to the bottom (from the top, for good and for one tick). Six axes on their way to their targets, swept over the tick it happens on
/// (#1495: the board reads a spacing that grew as `tag_grid::a_cap_at`, and a stop planned on a long tick saves less on the short ones after it).
type Schedule = (String, (f64, f64), Box<dyn Fn(usize, usize) -> f64>);

fn spacing_schedules() -> Vec<Schedule> {
    // (the window's bottom and top spacing in seconds: ratios 2, 4 and 16, and the window the engine declares at its 800 Hz, ratio about 40)
    let windows = [
        (1.25e-3, 2.5e-3),
        (1.25e-3, 5e-3),
        (0.3125e-3, 5e-3),
        filter_spacing_window(800.0),
    ];
    let mut out: Vec<Schedule> = Vec::new();
    for (lo, hi) in windows {
        out.push((
            format!("{lo}->{hi} s for one tick"),
            (lo, hi),
            Box::new(move |k, at| if k == at { hi } else { lo }),
        ));
        out.push((
            format!("{hi}->{lo} s for one tick"),
            (lo, hi),
            Box::new(move |k, at| if k == at { lo } else { hi }),
        ));
        out.push((
            format!("{hi}->{lo} s for good"),
            (lo, hi),
            Box::new(move |k, at| if k >= at { lo } else { hi }),
        ));
        out.push((
            format!("{lo}->{hi} s for good"),
            (lo, hi),
            Box::new(move |k, at| if k >= at { hi } else { lo }),
        ));
    }
    out
}

/// A stop planned on any tick can be carried out on every later tick, whatever spacings come within the declared window (#1495): the pose never
/// passes a target, at whichever tick the spacing changes.
#[test]
fn a_spacing_that_changes_within_the_declared_window_during_a_stop_does_not_pass_the_target() {
    let mut bad = Vec::new();
    let mut short = Vec::new();
    for (name, lo_hi, dt_at) in spacing_schedules() {
        for at in 1..600usize {
            let mut f = PoseFilter::with_spacing_window(lo_hi.0, lo_hi.1);
            let tgt = [20.0; LEGS];
            let mut worst = f64::MIN;
            for k in 0..3000 {
                let x = f.step(&tgt, dt_at(k, at));
                for i in 0..LEGS {
                    worst = worst.max(past(x[i], tgt[i]));
                }
            }
            if worst > DUST {
                bad.push(format!("{name} at tick {at}: +{worst:.3e}"));
            }
            if f.shortfalls() > 0 {
                short.push(format!(
                    "{name} at tick {at}: {} (tick, axis) pairs",
                    f.shortfalls()
                ));
            }
        }
    }
    // The invariant the bound rests on, counted by itself and not through its effect: no axis is allowed less than its planned stop owes. The
    // overshoot above is the effect (1.3e-4 deg on one schedule, from a cut of 1e-12 that grew over the stop); this is the cause (#1495).
    assert!(
        short.is_empty(),
        "{} schedules allowed an axis less than its planned stop owed; first few: {:#?}",
        short.len(),
        &short[..short.len().min(6)]
    );
    assert!(
        bad.is_empty(),
        "{} changes passed a target; worst few: {:#?}",
        bad.len(),
        &bad[..bad.len().min(6)]
    );
}

/// The filter counts the steps taken at a spacing outside the window it was declared for, on the spacing as it came (a span over the
/// longest is stepped at the longest, and still counted), in `step`, `brake` and `note_spacing` alike; a steady filter declares none.
#[test]
fn the_filter_counts_each_step_outside_its_declared_window() {
    let tgt = [5.0; LEGS];
    let (lo, hi) = (1.25e-3, 5e-3);
    let mut f = PoseFilter::with_spacing_window(lo, hi);
    for dt in [lo, hi, 2e-3, 3e-3] {
        f.step(&tgt, dt);
    }
    assert_eq!(f.spacing_violations(), 0, "spacings in the window");
    f.step(&tgt, lo * 0.5);
    assert_eq!(f.spacing_violations(), 1, "a step under the window");
    f.step(&tgt, hi * 1.5);
    assert_eq!(f.spacing_violations(), 2, "a step over the window");
    f.brake(hi * 4.0);
    assert_eq!(f.spacing_violations(), 3, "a brake over the window");
    f.brake(lo * 0.1);
    assert_eq!(f.spacing_violations(), 4, "a brake under the window");
    f.note_spacing(hi * 2.0);
    assert_eq!(
        f.spacing_violations(),
        5,
        "a tick not stepped, over the window"
    );
    f.note_spacing(lo);
    f.step(&tgt, hi);
    assert_eq!(f.spacing_violations(), 5, "spacings in the window again");

    let mut steady = PoseFilter::new();
    for dt in [1e-4, 1.25e-3, 5e-3, 1.0] {
        steady.step(&tgt, dt);
    }
    assert_eq!(
        steady.spacing_violations(),
        0,
        "a steady stream declares no window"
    );
}

/// A target that jumps nearer than the fastest stop reaches, or behind the axis, is a stop nothing can carry out: `shortfalls` counts it
/// although `need` (capped at `STREAM_A_MAX`) is paid whole by the budget, and counts nothing for the approach before it (#1514).
#[test]
fn a_target_jumped_nearer_than_the_fastest_stop_counts_as_a_shortfall() {
    for (axis, far) in [(0_usize, 400.0_f64), (3, 60.0)] {
        let mut tgt = [0.0; LEGS];
        tgt[axis] = far;
        let mut f = PoseFilter::new();
        // up to speed, well short of the target: no shortfall on the way
        while f.x[axis] < 0.4 * far {
            f.step(&tgt, DT);
        }
        assert!(f.v[axis] > 1.0, "axis {axis} is moving");
        assert_eq!(f.shortfalls(), 0, "axis {axis}: an approach is payable");
        let mut near = tgt;
        near[axis] = f.x[axis] + 1e-3 * f.v[axis].signum(); // 1 um ahead: B(v, STREAM_A_MAX) is far more
        f.step(&near, DT);
        assert!(f.shortfalls() >= 1, "axis {axis}: a stop nothing can make");
        let mut behind = tgt;
        behind[axis] = f.x[axis] - 1.0; // already past it, still moving
        let before = f.shortfalls();
        f.step(&behind, DT);
        assert!(
            f.shortfalls() > before,
            "axis {axis}: past the target, moving"
        );
    }
}
