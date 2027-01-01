//! What the board reads of the tag spacing, and the one crank-acceleration budget every producer of crank angles plans under (`A_G`), with the crank
//! speed no frame reads as a jump at (`V_G`).
//!
//! The board (`accel_check`, `firmware/g474/core/fw_admit.c`) takes `v = dq / dt` over each TARGET's tag spacing and reads
//! `|v2 - v1| / ((dt + dt_prev) / 2)` against `FW_ACCEL_LIM`. Of angles that are samples of one path that reading is a mean of the path's own
//! acceleration over the two spacings (the second divided difference; the weights are positive and sum to one), so it is never over the most
//! the path was planned at, whatever the spacings are. The pose filter sends such samples (`engine/pose_filter.rs` `shed`, `propose`). (A producer that steps its
//! velocity instead, `v += a dt; x += v dt`, is read at `a * 2 rho / (1 + rho)`, `rho = dt / dt_prev`: twice `a` when a spacing grows without bound.)
//!
//! `A_G` is that budget, the single owner of the number: `firmware/g474/test/ut_accel_spacing.c` derives it the same way on the firmware side
//! and asserts the board does not fault at it with every term at its worst (`budget_a_g`); `a_g_is_the_firmwares_derivation` below pins the two
//! to one value. The filter must be the LAST stage on the crank angles with the ramps after it: a filter in pose space adds the inverse
//! kinematics' own curvature (`Jdot qdot`) as a fourth term. `PoseFilter` shares `A_G` among the pose axes by Jacobian gains (`engine/pose_filter.rs`), which
//! are an estimate, not a bound (#1515); `engine/crank_check.rs` takes the board's own reading of the cranks before each step.

use crate::AXES;
use crate::fw_cfg::{ACCEL_LIM, PLAY_DT, Q_HI, Q_LO};
use crate::safety::RAMP;
use crate::safety::accel::{A_TRIM, JUMP_PER_TICK_RAD};

/// The longest span the pose filter steps in one tick (`PoseFilter::step`, `brake`), the top of the spacing window `filter_spacing_window`
/// gives it: a longer gap is stepped this much and counted (`PoseFilter::spacing_violations`). A stop costs nothing for it (`PoseFilter::need`); the
/// budget of a stream off a certified region hardly does (`a_cap_at` falls to half of `A_G` as the ratio grows, 2254 deg/s^2 at 25 ms / 0.624 ms).
///
/// Derived from the daemon's measured tag spacing (max-physical-lab/stewart-platform-2-0#1495, contract-review's table): the longest the
/// daemon wrote was 22.9 ms (SIM, 20 spinners, 60 s hold, job 33837; 14.2 ms unloaded, p99.99 4.26 ms); 25 ms is that plus about 10 %. The
/// REAL daemon's spacing is unmeasured: REAL motion waits until it is, or `spacing_violations` reads 0 over a REAL hold, and the window is then
/// re-derived if it exceeds this (max-physical-lab/stewart-platform-2-0#1506).
pub const FILTER_DT_MAX_S: f64 = 0.025;

/// The longest span the filter's PD is integrated in one go: a longer step is taken in equal parts of at most this (`ω × 5 ms` = 0.675 keeps
/// the explicit PD stable and damped; `ω × 25 ms` = 3.4 would not).
pub const PD_SUBSTEP_S: f64 = 0.005;

/// The fraction of a period the RT loop lets a tick be late before it re-bases its grid (`sp2-daemon` `rt_loop::tick_times`): the next tag is
/// then a whole period on from the late one, and no two tags are closer than this fraction of a period. The loop's pacing floor, which
/// `filter_spacing_window` declares to the pose filter, so the two cannot drift apart.
pub const LATE_REBASE_FRACTION: f64 = 0.5;

/// What the µs wire does to a tag: it rounds it to a whole microsecond, so a spacing may read up to this much under the one planned.
const TAG_ROUNDING_S: f64 = 1e-6;

/// The window `[least, greatest]` (s) the spacing of the pose filter's steps lies in for a loop at `rate_hz`, as it is declared to the filter
/// (`PoseFilter::with_spacing_window`): the least is the loop's pacing floor (`LATE_REBASE_FRACTION` of a period, less the
/// µs rounding, and not under the board's playout spacing `PLAY_DT`), the greatest the longest span the filter steps (`FILTER_DT_MAX_S`).
/// The ratio of the two is the `rho` of `a_cap_at`. A rate whose period is over the greatest has no window (the filter
/// then plans at the spacing it is given).
pub fn filter_spacing_window(rate_hz: f64) -> (f64, f64) {
    let least = (LATE_REBASE_FRACTION / rate_hz - TAG_ROUNDING_S).max(PLAY_DT);
    (least, FILTER_DT_MAX_S)
}

/// The room kept under the guard for what no term above names: a rounding of `FW_ACCEL_LIM` compared against, a spacing that the µs wire
/// rounds (`tag_us`), the divided difference's own f64.
pub const MARGIN_DEG_S2: f64 = 50.0;

/// The largest crank angle axis `i` may be commanded: its envelope's.
const fn q_max_rad(i: usize) -> f64 {
    if -Q_LO[i] > Q_HI[i] {
        -Q_LO[i]
    } else {
        Q_HI[i]
    }
}

/// One unit in the last place of an f32 at `q` rad: a crank angle goes to the board as an f32 (`wire`), and an f32 rounds to the nearest,
/// so the rounding error is at most half of it, alternating in sign from one frame to the next in the worst case.
const fn f32_ulp(q: f64) -> f64 {
    let bits = (q as f32).to_bits();
    (f32::from_bits(bits + 1) - f32::from_bits(bits)) as f64
}

/// The board's reading of an f32 rounding error of `+-ulp/2` alternating, at the least spacing the board's extrapolation divides by
/// (`FW_PLAY_DT`): a second difference of `2 ulp`, over `s^2`, in deg/s^2.
pub const fn f32_worst_deg_s2(q_max: f64) -> f64 {
    2.0 * f32_ulp(q_max) / (PLAY_DT * PLAY_DT) * (180.0 / std::f64::consts::PI)
}

/// The crank acceleration an axis under the guard `a_lim`, commanded to `q_max` rad at the most, may be planned at, deg/s^2: the guard less two
/// ramps (trim and switch, `RAMP_ACC` = 1 rad/s^2 each, `A_TRIM` in deg/s^2; they step their velocity on top of the filter at the same sign),
/// less the f32 rounding at the least spacing, less `MARGIN_DEG_S2`.
pub const fn a_budget(a_lim: f64, q_max: f64) -> f64 {
    a_lim - 2.0 * A_TRIM - f32_worst_deg_s2(q_max) - MARGIN_DEG_S2
}

/// `a_budget` of the axis with the least. On the Stewart the board then reads, at a ratio `rho`, at most
/// `A_G + 2 A_TRIM 2rho/(1+rho) + F32/rho`: largest at `rho = 1` for `rho >= 1` (4950 deg/s^2) and 4627 as `rho` grows, under the guard's 5000.
pub const A_G: f64 = {
    let mut least = a_budget(ACCEL_LIM[0], q_max_rad(0));
    let mut i = 1;
    while i < AXES {
        let of = a_budget(ACCEL_LIM[i], q_max_rad(i));
        if of < least {
            least = of;
        }
        i += 1;
    }
    least
};

/// The fastest a crank may turn (deg/s) for no frame to be a jump, whatever its spacing: the engine's own guard gives every frame `JUMP_PER_TICK_RAD`, the
/// longest is `FILTER_DT_MAX_S`, and the trim and the switch turn it on top of the filter at up to `RAMP` each. 74.3 deg/s.
pub const V_G: f64 =
    (JUMP_PER_TICK_RAD / FILTER_DT_MAX_S - 2.0 * RAMP) * (180.0 / std::f64::consts::PI);

/// The most crank acceleration (deg/s^2) for the board to read at most `A_G` of a velocity stepped by it, over a spacing `rho` times the one before:
/// `A_G (1 + rho) / (2 rho)`; for `rho >= 1` it falls as `rho` grows (from `A_G` to half of it). What the stops of a pose
/// stream off a certified region (`PoseFilter::follow_with`) and the crank brake are planned at.
pub fn a_cap_at(rho: f64) -> f64 {
    A_G * (1.0 + rho) / (2.0 * rho)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::safety::accel::check_jump;

    /// `A_G` against the derivation written out the way `ut_accel_spacing.c` writes it: the ulp of 2.37 rad is 2^-22 (2.37 is in [2, 4)),
    /// `2 ulp / FW_PLAY_DT^2` rad/s^2, two ramps of 57.2958 deg/s^2, margin 50: 4398.2, the number the firmware test holds from 4390 to 4400.
    #[test]
    fn a_g_is_the_firmwares_derivation() {
        assert!((2.0..4.0).contains(&q_max_rad(0)), "{}", q_max_rad(0));
        let ulp = 2.0_f64.powi(-22);
        assert_eq!(f32_ulp(q_max_rad(0)), ulp);
        let f32_worst = 2.0 * ulp / (0.25e-3 * 0.25e-3) * 180.0 / std::f64::consts::PI;
        let a_g = ACCEL_LIM[0] - 2.0 * 180.0 / std::f64::consts::PI - f32_worst - 50.0;
        assert!((A_G - a_g).abs() < 1e-9, "{A_G} {a_g}");
        const { assert!(A_G > 4390.0 && A_G < 4400.0) };
    }

    /// The window the engine declares at 800 Hz: half a period less the wire's µs, to the filter's longest span; its ratio is the `rho` of
    /// `a_cap_at` (about 40: 2254 deg/s^2 of `A_G`'s 4398).
    #[test]
    fn the_window_at_800_hz_is_half_a_period_to_the_longest_span() {
        let (least, greatest) = filter_spacing_window(800.0);
        assert_eq!(greatest, FILTER_DT_MAX_S);
        assert!((least - (0.625e-3 - 1e-6)).abs() < 1e-12, "{least}");
        assert!((39.9..40.3).contains(&(greatest / least)));
        // a loop that paces on a quarter of a period more than the window's floor is inside it: the floor is the loop's pacing floor
        assert!(least < LATE_REBASE_FRACTION / 800.0);
        // the board's playout spacing is a floor of its own
        assert!(filter_spacing_window(1e6).0 >= PLAY_DT);
    }

    /// A crank at `V_G`, with the trim and the switch ramping on top at their full speed, is no jump at any spacing of the window, and at the longest there
    /// is no speed to spare.
    #[test]
    fn a_crank_at_the_greatest_speed_is_no_jump_at_any_spacing() {
        let (least, greatest) = filter_spacing_window(800.0);
        let step = |v: f64, dt: f64| {
            let q = [(v.to_radians() + 2.0 * RAMP) * dt; crate::AXES];
            check_jump(
                &q,
                Some((&[0.0; crate::AXES], 0.0)),
                &[0.0; crate::AXES],
                dt,
                800.0,
            )
        };
        for dt in [least, 1.0 / 800.0, greatest * (1.0 - 1e-9)] {
            assert!(step(V_G, dt).is_ok(), "{dt} s");
        }
        assert!(step(1.001 * V_G, greatest).is_err());
    }

    #[test]
    fn the_cap_is_the_budget_over_the_boards_factor() {
        assert_eq!(a_cap_at(1.0), A_G);
        for rho in [0.0625, 0.25, 1.0, 1.1, 2.5, 16.0] {
            // the board reads a * 2 rho / (1 + rho): at the cap, exactly A_G
            let read = a_cap_at(rho) * 2.0 * rho / (1.0 + rho);
            assert!((read - A_G).abs() < 1e-9, "rho {rho}: {read}");
        }
        assert!(a_cap_at(16.0) > A_G / 2.0);
    }
}
