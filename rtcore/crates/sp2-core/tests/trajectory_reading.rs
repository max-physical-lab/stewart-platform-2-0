//! What the board reads of a stored trajectory (max-physical-lab/stewart-platform-2-0#1488).
//!
//! `TrajectoryStore` holds a plan sampled at `dt_store`; the engine evaluates it at the tag of each tick. The board (`accel_check`,
//! `firmware/g474/core/fw_admit.c`) takes the second divided difference of the poses it is sent over the tag spacings: `v = dq / s`,
//! reading `|v2 - v1| / ((s1 + s2) / 2)`. With a polyline between the stored samples the slope changes by `a * dt_store` at every knot, so a
//! window across one knot reads `a * dt_store / s`: `host/served/orders.py ready` stores `dt_store = max(1/rate, dur/15000)`, 5 ms for
//! a 75 s plan and 8 ms for a 120 s plan, against a tag spacing of 1.25 ms.
//!
//! The runs below are whole plans as `ready` stores them, evaluated at every tick of the plan and of three hold frames before and after
//! it (the board reads the hold -> plan and plan -> hold windows too), and the board's reading is the largest over the run, divided by the
//! plan's own peak acceleration (taken from the plan's formula, not from the store).
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::PI;

use sp2_core::engine::{TrajectoryStore, spline_curvature};

const RATE: f64 = 800.0;
const HOLD_FRAMES: i64 = 3;

/// What the stored curve may add to a plan's own peak acceleration: a plan is certified at `A_PLAN` (host/safety/accel.py, 4943 deg/s^2)
/// against the board's 5000, 5000 / 4943 = 1.0115.
const BOUND: f64 = 1.0115;

/// A smooth plan that starts and ends at rest: a 1 Hz and a 3 Hz sine under a raised-sine envelope.
fn sines(t: f64, dur: f64) -> f64 {
    let env = (PI * t / dur).sin().powi(2);
    let w = 2.0 * PI;
    env * ((w * t).sin() + 0.5 * (w * 3.0 * t + 1.0).sin())
}

/// The minimum-jerk move of distance 1 in `dur` (`host/rules/planning.py`): rest at both ends, acceleration zero there.
fn min_jerk(t: f64, dur: f64) -> f64 {
    let x = (t / dur).clamp(0.0, 1.0);
    10.0 * x.powi(3) - 15.0 * x.powi(4) + 6.0 * x.powi(5)
}

/// Acceleration 1 for half the time and -1 for the rest: a rest-to-rest move with acceleration at both ends and a jump in the middle.
fn bang_bang(t: f64, dur: f64) -> f64 {
    let h = dur / 2.0;
    let t = t.clamp(0.0, dur);
    if t <= h {
        0.5 * t * t
    } else {
        0.5 * h * h + h * (t - h) - 0.5 * (t - h) * (t - h)
    }
}

/// The plan's peak acceleration from its formula, by a central second difference at 0.1 ms over the whole run.
fn plan_peak(plan: &dyn Fn(f64) -> f64, dur: f64) -> f64 {
    let h = 1e-4;
    let n = (dur / h) as usize;
    let mut peak = 0.0f64;
    for k in 1..n {
        let t = k as f64 * h;
        let a = (plan(t + h) - 2.0 * plan(t) + plan(t - h)) / (h * h);
        peak = peak.max(a.abs());
    }
    peak
}

/// The store as `ready` fills it: `n = ceil(dur / max(1/rate, dur/15000)) + 1`, `dt = dur / (n - 1)`.
fn stored(plan: &dyn Fn(f64) -> f64, dur: f64) -> (TrajectoryStore, f64) {
    let n = (dur / (1.0 / RATE).max(dur / 15000.0)).ceil() as usize + 1;
    let dt = dur / (n - 1) as f64;
    let poses: Vec<[f64; 6]> = (0..n)
        .map(|k| [plan(k as f64 * dt), 0.0, 0.0, 0.0, 0.0, 0.0])
        .collect();
    let mut st = TrajectoryStore::with_capacity(16_000);
    assert!(st.load(1, dt, &poses, &spline_curvature(&poses)));
    (st, dt)
}

/// The board's reading over a run of tags `s` apart (`accel_check`: v = dq / s, |v2 - v1| / ((s1 + s2) / 2)), largest over the run, with
/// `HOLD_FRAMES` frames before it (the engine holds the first pose) and after it (the last).
fn board_reading(st: &TrajectoryStore, dur: f64, s: f64) -> f64 {
    let mut worst = 0.0f64;
    let (mut prev_q, mut prev_v) = (f64::NAN, f64::NAN);
    let n = (dur / s) as i64;
    for k in -HOLD_FRAMES..=n + HOLD_FRAMES {
        let q = st.eval(k as f64 * s).0[0];
        if prev_q.is_finite() {
            let v = (q - prev_q) / s;
            if prev_v.is_finite() {
                worst = worst.max((v - prev_v).abs() / s);
            }
            prev_v = v;
        }
        prev_q = q;
    }
    worst
}

fn ratio(plan: &dyn Fn(f64) -> f64, dur: f64, s: f64) -> (f64, f64) {
    let (st, dt) = stored(plan, dur);
    (dt, board_reading(&st, dur, s) / plan_peak(plan, dur))
}

#[test]
fn a_75_s_plan_reads_the_plans_own_acceleration_at_the_tick_spacing() {
    let plan = |t: f64| sines(t, 75.0);
    let (dt, r) = ratio(&plan, 75.0, 1.0 / RATE);
    println!(
        "75 s plan: dt_store {:.3} ms, tick spacing 1.25 ms: reading / plan peak = {r:.3}",
        dt * 1e3
    );
    assert!(
        r <= BOUND,
        "75 s plan (dt_store {} ms): the board reads {r:.3} x the plan's peak",
        dt * 1e3
    );
}

#[test]
fn a_120_s_plan_reads_the_plans_own_acceleration_at_the_tick_spacing() {
    let plan = |t: f64| sines(t, 120.0);
    let (dt, r) = ratio(&plan, 120.0, 1.0 / RATE);
    println!(
        "120 s plan: dt_store {:.3} ms, tick spacing 1.25 ms: reading / plan peak = {r:.3}",
        dt * 1e3
    );
    assert!(
        r <= BOUND,
        "120 s plan (dt_store {} ms): the board reads {r:.3} x the plan's peak",
        dt * 1e3
    );
}

/// The tag spacings are the grid's at the timescales 0.25 .. 4 and its catch-up (5.5 ms).
const SPACINGS: [f64; 6] = [0.3125e-3, 0.625e-3, 1.25e-3, 2.5e-3, 5.0e-3, 5.5e-3];

#[test]
fn a_short_plan_reads_the_plans_own_acceleration_at_every_tag_spacing() {
    let plan = |t: f64| sines(t, 8.0);
    for s in SPACINGS {
        let (_dt, r) = ratio(&plan, 8.0, s);
        println!(
            "8 s plan, tag spacing {:.4} ms: reading / plan peak = {r:.3}",
            s * 1e3
        );
        assert!(
            r <= BOUND,
            "tag spacing {} ms: the board reads {r:.3} x the plan's peak",
            s * 1e3
        );
    }
}

#[test]
fn a_minimum_jerk_move_reads_its_own_acceleration_at_every_tag_spacing_and_stored_spacing() {
    // The host's moves (host/rules/planning.py): short (dt_store 1.25 ms) and long (dt_store 8 ms, a 120 s move).
    for dur in [0.5, 2.0, 120.0] {
        let plan = |t: f64| min_jerk(t, dur);
        for s in SPACINGS {
            let (dt, r) = ratio(&plan, dur, s);
            println!(
                "min-jerk {dur} s (dt_store {:.3} ms), tag spacing {:.4} ms: reading / plan peak = {r:.3}",
                dt * 1e3,
                s * 1e3
            );
            assert!(
                r <= BOUND,
                "min-jerk {dur} s, tag spacing {} ms: the board reads {r:.3} x the plan's peak",
                s * 1e3
            );
        }
    }
}

/// A plan with acceleration at its ends and a jump in it (no caller makes one: the host's moves and routines are C^2). The ends are exact
/// (a cubic is reproduced, so no velocity step is given to the hold -> plan window); the jump is where a smooth curve through samples of a
/// discontinuous acceleration rings. The bound is what is measured (and printed): 1.00 at the stored spacing and above for a short plan, up to 1.26 x the plan's peak for a 120 s plan
/// (dt_store 8 ms) at any spacing (Catmull-Rom: 1.38 at 5 ms and 1.62 at 8 ms stored). A plan with a jump in its acceleration is certified at
/// the tick spacing, so a caller that makes one has to leave that much room.
#[test]
fn a_plan_with_acceleration_at_its_ends_is_not_given_a_velocity_step_by_the_curve() {
    const RINGING: f64 = 1.27;
    for dur in [2.0, 40.0, 120.0] {
        let plan = |t: f64| bang_bang(t, dur);
        for s in SPACINGS {
            let (dt, r) = ratio(&plan, dur, s);
            println!(
                "bang-bang {dur} s (dt_store {:.3} ms), tag spacing {:.4} ms: reading / plan peak = {r:.3}",
                dt * 1e3,
                s * 1e3
            );
            assert!(
                r <= RINGING,
                "bang-bang {dur} s, tag spacing {} ms: the board reads {r:.3} x the plan's peak",
                s * 1e3
            );
        }
    }
}

/// The curve stays within the samples' own range by a small margin: no overshoot past a plan's extremes beyond a fraction of a sample step.
#[test]
fn the_curve_stays_inside_the_plans_envelope() {
    for dur in [2.0, 120.0] {
        let plan = |t: f64| bang_bang(t, dur);
        let (st, dt) = stored(&plan, dur);
        let (mut lo, mut hi) = (f64::MAX, f64::MIN);
        for k in 0..=(dur / 1e-4) as usize {
            let q = st.eval(k as f64 * 1e-4).0[0];
            lo = lo.min(q);
            hi = hi.max(q);
        }
        let top = plan(dur);
        let step = (plan(dur) - plan(dur - dt)).abs();
        assert!(
            lo >= -0.01 * step && hi <= top + 0.01 * step,
            "bang-bang {dur} s: the curve runs {lo}..{hi} for a plan that runs 0..{top}"
        );
    }
}
