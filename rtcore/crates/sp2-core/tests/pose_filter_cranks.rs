//! The pose filter's crank check: the board's own reading of what the filter sends, over the step and over the stop after it
//! (max-physical-lab/stewart-platform-2-0#1515). The rig is the symmetric toy one: its gain passes the fixed 0.50 deg/mm within ~25 mm of its reach edge.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used)]

use sp2_core::AXES;
use sp2_core::engine::PoseFilter;
use sp2_core::engine::crank_check::{OVERSHOOT_IK, WORK_IK};
use sp2_core::machine::stewart::kin::CrankIK;
use sp2_core::safety::accel::{AccelGuard, GuardTrip};
use sp2_core::tag_grid::{A_G, filter_spacing_window};

mod common;
use common::symmetric_ik;

/// What a run of the filter through the board's guard came to.
struct Run {
    trip: Option<GuardTrip>,
    /// The highest second difference the guard read (deg/s^2).
    peak: f64,
    filter: PoseFilter,
    /// The ticks whose pose was outside the reach (the engine does not send it).
    left: u32,
    /// The farthest the filter went past `target` on any axis, signed toward the target's side (mm, deg).
    past: f64,
}

/// Streams `target_at(k)` from the zero pose, `ticks` ticks of spacing `dt_at(k)`, the sent cranks through the board's `AccelGuard`, as the engine
/// sends them: a pose out of the reach is not sent (the last cranks go again) and the filter is reset to the last pose that was
/// (`ControlEngine::command_pose`). With `checked` the filter takes the crank check.
fn drive(
    ik: &CrankIK,
    mut f: PoseFilter,
    ticks: usize,
    dt_at: impl Fn(usize) -> f64,
    target_at: impl Fn(usize) -> [f64; AXES],
    checked: bool,
    work_ik: u64,
) -> Run {
    let mut g = AccelGuard::new();
    let mut q = ik.reach(&[0.0; AXES], None, None).0;
    let (mut peak, mut last_x, mut left, mut past, mut t) = (0.0_f64, [0.0; AXES], 0, 0.0_f64, 0.0);
    for k in 0..ticks {
        let (dt, target) = (dt_at(k), target_at(k));
        t += dt;
        let x = if checked {
            f.step_within(&target, dt, ik, work_ik)
        } else {
            f.step(&target, dt)
        };
        let (nq, ok) = ik.reach(&x, Some(&q), None);
        if ok.iter().all(|&b| b) {
            (q, last_x) = (nq, x);
        } else {
            left += 1;
            f.reset(last_x);
        }
        for i in 0..AXES {
            if target[i].is_finite() && target[i] != 0.0 {
                past = past.max((x[i] - target[i]) * target[i].signum());
            }
        }
        if let Err(trip) = g.push(t, &q) {
            return Run {
                trip: Some(trip),
                peak,
                filter: f,
                left,
                past,
            };
        }
        if let Some(a) = g.last_a {
            peak = peak.max(a.iter().cloned().fold(0.0, f64::max));
        }
    }
    Run {
        trip: None,
        peak,
        filter: f,
        left,
        past,
    }
}

/// `target` held from the first tick, at 800 Hz.
fn run(ik: &CrankIK, target: [f64; AXES], checked: bool) -> Run {
    drive(
        ik,
        PoseFilter::new(),
        1600,
        |_| 1.0 / 800.0,
        |_| target,
        checked,
        WORK_IK,
    )
}

fn steep_targets() -> Vec<(&'static str, [f64; AXES])> {
    vec![
        ("x 160", [160.0, 0.0, 0.0, 0.0, 0.0, 0.0]),
        ("x 168", [168.0, 0.0, 0.0, 0.0, 0.0, 0.0]),
        ("x, z, pitch, yaw", [120.0, 0.0, 60.0, 0.0, 30.0, 40.0]),
    ]
}

/// The fixed-gain budget alone (`step`) sends the cranks past the guard where the gain is more than the budget assumed; the same stream under the
/// check never reads above `A_G`, and the check never had to give up (`crank_shortfalls`).
#[test]
fn a_stream_into_a_steep_pose_stays_under_the_guard_where_fixed_gains_trip() {
    let ik = symmetric_ik();
    for (name, target) in steep_targets() {
        let Run { trip, peak, .. } = run(&ik, target, false);
        assert!(
            trip.is_some(),
            "{name}: premise: the fixed-gain budget trips here (peak {peak:.0})"
        );
        let Run {
            trip,
            peak,
            filter: f,
            ..
        } = run(&ik, target, true);
        assert_eq!(trip, None, "{name}: the checked filter tripped the guard");
        assert!(
            peak <= A_G * (1.0 + 1e-9),
            "{name}: read {peak:.0} > {A_G:.0}"
        );
        assert_eq!(
            f.crank_shortfalls(),
            0,
            "{name}: even the brake failed the check"
        );
        assert!(
            f.crank_limited() > 0,
            "{name}: the check never limited a step"
        );
    }
}

/// Where the fixed gains hold, the check takes nothing: the same stream, step for step (the poses are bit-for-bit those of `step`).
#[test]
fn where_the_budget_holds_the_check_changes_nothing() {
    let ik = symmetric_ik();
    let dt = 1.0 / 800.0;
    let target = [60.0, 0.0, 0.0, 0.0, 0.0, 0.0];
    let (mut a, mut b) = (PoseFilter::new(), PoseFilter::new());
    for _ in 0..800 {
        assert_eq!(a.step(&target, dt), b.step_with(&target, dt, &ik));
    }
    assert_eq!(b.crank_limited(), 0);
}

/// How far past a target the filter may be (mm): rounding, as `DUST` of `pose_filter_overshoot`. The plan's every step sheds at least what the stop at
/// the target owes (`need`), which is the invariant of #1495: no step the check chooses takes the axis past it.
const PAST_DUST: f64 = 1e-9;

/// The edge of the reach along x (mm): the greatest x the rig solves.
fn reach_edge(ik: &CrankIK) -> f64 {
    let (mut lo, mut hi) = (0.0f64, 300.0f64);
    for _ in 0..40 {
        let mid = 0.5 * (lo + hi);
        if ik
            .solve(&[mid, 0.0, 0.0, 0.0, 0.0, 0.0], None, None)
            .is_ok()
        {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    lo
}

/// A smooth stream along x that ends 2 um short of the edge of the reach, its target moving every tick: the stop plan that held on one tick must
/// still hold on the next, though the target moved (`crank_check`: the plan is kept, its next step is always a candidate). Before it was, the plan
/// was made anew toward the target of the tick, the ladder's levels of two ticks were not the same steps, and from 0.26 mm of the edge on no stop
/// held: the reading climbed to 5357 deg/s^2 and tripped the guard (the engine-level case of `pose_filter_edges`).
fn edge_approach(spacing: Spacing) -> Run {
    edge_approach_within(spacing, 0.002, WORK_IK)
}

/// `edge_approach` that ends `short` mm from the edge, with the tick's verification work set to `work_ik` solves.
fn edge_approach_within(spacing: Spacing, short: f64, work_ik: u64) -> Run {
    let ik = symmetric_ik();
    let near = reach_edge(&ik) - short;
    let (least, greatest) = filter_spacing_window(800.0);
    let (f, dt_at): (_, Box<dyn Fn(usize) -> f64>) = match spacing {
        Spacing::Steady => (PoseFilter::new(), Box::new(|_| 1.0 / 800.0)),
        Spacing::Fixed(dt) => (
            PoseFilter::with_spacing_window(least, greatest),
            Box::new(move |_| dt),
        ),
        Spacing::Any(lo, hi) => (
            PoseFilter::with_spacing_window(least, greatest),
            Box::new(move |k| lo + (hi - lo) * (k as f64 * 0.618_034).fract()),
        ),
        Spacing::Stalls(dt) => (
            PoseFilter::with_spacing_window(least, greatest),
            Box::new(move |k| match k % 50 {
                48 => dt,
                49 => least,
                _ => 1.0 / 800.0,
            }),
        ),
    };
    // the stream's time is its own: the same 2.25 s of smoothstep and 0.5 s of rest at any spacing
    let (mut t, mut times) = (0.0, vec![]);
    while t < 2.75 {
        t += dt_at(times.len());
        times.push(t);
    }
    let target_at = |k: usize| {
        let u = (times[k] / 2.25).min(1.0);
        [(u * u * (3.0 - 2.0 * u)) * near, 0.0, 0.0, 0.0, 0.0, 0.0]
    };
    drive(&ik, f, times.len(), dt_at, target_at, true, work_ik)
}

/// The spacings an approach is streamed at.
#[derive(Debug, Clone, Copy)]
enum Spacing {
    /// 800 Hz, no declared window.
    Steady,
    /// The window, one spacing (s).
    Fixed(f64),
    /// The window, every tick another spacing between the two (s).
    Any(f64, f64),
    /// The window, 800 Hz with a tick this late (s) every 50, and the next at the least spacing.
    Stalls(f64),
}

#[test]
fn an_approach_to_the_edge_of_the_reach_never_loses_its_stop_plan() {
    let r = edge_approach(Spacing::Steady);
    assert_eq!(r.trip, None, "the guard tripped (peak {:.0})", r.peak);
    assert!(
        r.peak <= A_G * (1.0 + 1e-9),
        "read {:.0} > {A_G:.0}",
        r.peak
    );
    assert_eq!(
        r.filter.crank_shortfalls(),
        0,
        "a step had no verified plan"
    );
    assert_eq!(r.left, 0, "the stream left the reach");
    assert!(
        r.past <= PAST_DUST,
        "the filter went {:.3e} mm past its target",
        r.past
    );
    assert!(
        r.filter.crank_tail() > 0,
        "premise: the plan's own next step was taken where no other passed"
    );
    // it arrives: the stream rests 0.5 s on its target, and the filter ends within the stop-short gap the engine's own edge test bounds (0.0125 mm)
    let gap = reach_edge(&symmetric_ik()) - 0.002 - r.filter.x[0];
    assert!(
        (0.0..0.0125).contains(&gap),
        "the filter rests {gap:.6} mm from its target"
    );
    // the budget is a speed choice (`WORK_IK`: the smallest with no measured loss): the tail is always verified, and what the budget gives up
    // against one with no limit is none of the approach's speed or arrival
    assert_eq!(
        r.filter.crank_unverified(),
        0,
        "a step's stop was not verified at 800 Hz"
    );
    let free = edge_approach_within(Spacing::Steady, 0.002, 1_000_000);
    assert_eq!(
        free.filter.crank_budget_out(),
        0,
        "premise: no limit, no end"
    );
    eprintln!(
        "work {WORK_IK}: x {:.9} vs {:.9} unlimited, budget out {}",
        r.filter.x[0],
        free.filter.x[0],
        r.filter.crank_budget_out()
    );
    assert!(
        (r.filter.x[0] - free.filter.x[0]).abs() < 1e-6,
        "the budget cost the approach its arrival: {} against {} mm",
        r.filter.x[0],
        free.filter.x[0]
    );
    assert!(
        r.filter.crank_work_max() <= WORK_IK + OVERSHOOT_IK,
        "a tick spent {} solves of {WORK_IK} (+{OVERSHOOT_IK})",
        r.filter.crank_work_max()
    );
}

/// A tick whose work runs out takes the plan's next step (or the best part of the proposal verified before it ran out) and never a step that is not
/// verified: the approach under a budget far below what the stop plans need still stays under the guard, with no step without a plan, and still
/// moves (each tick a fresh budget; a plan longer than the budget is no plan, so the speed is capped where the stop fits it). The solves a tick
/// spends stay within the budget and `OVERSHOOT_IK` (the unmetered tail, the history and the step's cranks, and the last step a verification began).
#[test]
fn a_tick_whose_work_runs_out_takes_the_plans_step_and_stays_under_the_guard() {
    const SMALL: u64 = 200;
    let r = edge_approach_within(Spacing::Steady, 0.002, SMALL);
    eprintln!(
        "work {SMALL}: x {:.3} mm, budget out {}, work max {}, tail {}",
        r.filter.x[0],
        r.filter.crank_budget_out(),
        r.filter.crank_work_max(),
        r.filter.crank_tail()
    );
    assert_eq!(r.trip, None, "the guard tripped (peak {:.0})", r.peak);
    assert!(
        r.peak <= A_G * (1.0 + 1e-9),
        "read {:.0} > {A_G:.0}",
        r.peak
    );
    assert_eq!(
        r.filter.crank_shortfalls(),
        0,
        "a step had no verified plan"
    );
    assert_eq!(r.left, 0, "the stream left the reach");
    assert!(
        r.filter.crank_budget_out() > 0,
        "premise: the budget ran out"
    );
    assert!(
        r.filter.crank_work_max() <= SMALL + OVERSHOOT_IK,
        "a tick spent {} solves of {SMALL}",
        r.filter.crank_work_max()
    );
    assert!(r.filter.x[0] > 1.0, "the filter did not move");
}

/// A step whose stop was not verified at its spacing (the spacing changed and the work ran out: #1518) leaves no plan to keep. Were the plan kept,
/// the next tick, at the spacing of that step, would take the plan's next step as verified and count nothing: the invariant (once a stop
/// plan holds, one holds on every later tick) would break without a trace.
#[test]
fn a_step_whose_stop_was_not_verified_leaves_no_plan_to_keep() {
    let ik = symmetric_ik();
    let (mut f, dt, target) = (
        PoseFilter::new(),
        1.0 / 800.0,
        [100.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    );
    for _ in 0..60 {
        f.step_with(&target, dt, &ik);
    }
    assert!(f.v[0] > 0.0, "premise: the filter is moving");
    assert_eq!(f.crank_unverified(), 0, "premise: a steady stream verifies");
    // two ticks at another spacing, each with work for nothing but its tail: the stop after neither can be verified
    for _ in 0..2 {
        f.step_within(&target, 1.1 * dt, &ik, 12);
    }
    assert_eq!(
        f.crank_unverified(),
        2,
        "the second tick took the first one's plan as verified"
    );
    assert_eq!(f.crank_shortfalls(), 0);
}

#[test]
fn an_approach_to_the_edge_at_every_steady_spacing_of_the_window_never_trips() {
    let (least, greatest) = filter_spacing_window(800.0);
    let mut dt = least;
    let mut grid = vec![];
    while dt < greatest {
        grid.push(dt);
        dt *= 2.0_f64.sqrt();
    }
    grid.push(greatest);
    for dt in grid {
        let r = edge_approach(Spacing::Fixed(dt));
        eprintln!(
            "spacing {:.4} ms: trip {:?} peak {:.0} shortfalls {} tail {} left {}",
            dt * 1e3,
            r.trip,
            r.peak,
            r.filter.crank_shortfalls(),
            r.filter.crank_tail(),
            r.left
        );
        assert_eq!(
            r.trip,
            None,
            "spacing {:.4} ms: the guard tripped (peak {:.0})",
            dt * 1e3,
            r.peak
        );
    }
}

/// Nor at spacings that change from tick to tick, or stall, up to the margin the certified space keeps from the edge. (Within half a millimetre of
/// the edge a spacing that changes can still trip, #1518: a crank's acceleration there varies too much within one step.)
#[test]
fn an_approach_to_the_certified_margin_at_changing_spacings_never_trips() {
    let any = [(1.2, 1.3), (0.9, 1.7), (0.7, 2.5), (0.63, 25.0)];
    let any = any.map(|(lo, hi)| Spacing::Any(lo * 1e-3, hi * 1e-3));
    let stalls = [2.5, 5.0, 12.5, 25.0].map(|ms| Spacing::Stalls(ms * 1e-3));
    for spacing in any.into_iter().chain(stalls) {
        let r = edge_approach_within(spacing, CERTIFIED_MARGIN, WORK_IK);
        assert_eq!(r.trip, None, "{spacing:?}: the guard tripped");
        assert!(
            r.peak <= A_G * (1.0 + 1e-9),
            "{spacing:?}: read {:.0}",
            r.peak
        );
        assert_eq!(r.filter.crank_shortfalls(), 0, "{spacing:?}");
        assert_eq!(r.left, 0, "{spacing:?}: the stream left the reach");
    }
}

/// A brake (the stream expired or was held) taken at any tick of the approach stops the filter under the guard, short of the target, whichever
/// of the plan's steps it is made of.
#[test]
fn a_brake_from_any_tick_of_the_edge_approach_stops_under_the_guard() {
    let ik = symmetric_ik();
    let near = reach_edge(&ik) - 0.002;
    let dt = 1.0 / 800.0;
    let target_at = |k: usize| {
        let u = (k as f64 / 1800.0).min(1.0);
        [(u * u * (3.0 - 2.0 * u)) * near, 0.0, 0.0, 0.0, 0.0, 0.0]
    };
    for from in (300..2000).step_by(100) {
        let mut f = PoseFilter::new();
        let mut g = AccelGuard::new();
        let mut q = ik.reach(&[0.0; AXES], None, None).0;
        let mut t = 0.0;
        let (mut past, mut peak) = (0.0_f64, 0.0_f64);
        for k in 0..from + 4000 {
            t += dt;
            let x = if k < from {
                f.step_with(&target_at(k), dt, &ik)
            } else {
                f.brake_with(dt, &ik).0
            };
            let (nq, ok) = ik.reach(&x, Some(&q), None);
            assert!(ok.iter().all(|&b| b), "brake from {from}: left the reach");
            q = nq;
            past = past.max(x[0] - target_at(from)[0]);
            assert!(
                g.push(t, &q).is_ok(),
                "brake from {from}: the guard tripped at tick {k}"
            );
            peak = peak.max(
                g.last_a
                    .map_or(0.0, |a| a.iter().cloned().fold(0.0, f64::max)),
            );
        }
        assert!(
            peak <= A_G * (1.0 + 1e-9),
            "brake from {from}: read {peak:.0}"
        );
        assert!(!f.is_moving(), "brake from {from}: not stopped");
        assert_eq!(
            f.crank_shortfalls(),
            0,
            "brake from {from}: no verified plan"
        );
        assert!(
            past <= PAST_DUST,
            "brake from {from}: {past:.3e} mm past the target"
        );
    }
}

/// The error ball E of the certified space (`space/error.py` `ERR`, 1.5 mm of tip): a certified pose is feasible with every pose within E of it.
const CERTIFIED_MARGIN: f64 = 1.5;

/// A stream toward a target across the edge of the reach, from a rest at some distance from it: the filter (the runtime spacing window) stops short of
/// the edge and holds still, with no trip and no crossing, where main's first step from 10 um or more away landed in the edge's steep band and tripped
/// the guard (#1504). The band it will not enter is under E, the margin the certified space keeps from the edge, so a certified pose is never one it
/// cannot reach. Measured on this rig (800 Hz, the window of `filter_spacing_window`): from 3 mm it goes on to 0.138 mm and stops, from 1 mm to 0.113,
/// from 0.5 to 0.103.
#[test]
fn the_filter_stops_short_of_the_edge_by_less_than_the_certified_margin() {
    let ik = symmetric_ik();
    let edge = reach_edge(&ik);
    let (least, greatest) = filter_spacing_window(800.0);
    let dt = 1.0 / 800.0;
    for gap in [0.010, 0.5, 1.0, 3.0] {
        let (near, far) = (edge - gap, edge + 50.0);
        // 800 ticks to rest at `near` (the guard reads them too), then 300 toward the far target
        let target_at = |k: usize| [if k < 800 { near } else { far }, 0.0, 0.0, 0.0, 0.0, 0.0];
        let f = PoseFilter::with_spacing_window(least, greatest);
        let r = drive(&ik, f, 1100, |_| dt, target_at, true, WORK_IK);
        let stopped_at = edge - r.filter.x[0];
        eprintln!(
            "gap {gap} mm: stopped {stopped_at:.4} mm from the edge, left {}",
            r.left
        );
        assert_eq!(
            r.trip, None,
            "gap {gap}: the guard tripped (peak {:.0})",
            r.peak
        );
        assert_eq!(r.left, 0, "gap {gap}: the stream crossed the edge");
        assert!(
            stopped_at > 0.0 && stopped_at <= CERTIFIED_MARGIN,
            "gap {gap}: the filter holds {stopped_at:.4} mm from the edge, over the {CERTIFIED_MARGIN} mm the certified space keeps from it"
        );
        if gap > CERTIFIED_MARGIN {
            assert!(
                stopped_at < gap - 1.0,
                "premise: from {gap} mm the filter went on toward the edge ({stopped_at:.4} mm from it)"
            );
        }
    }
}
