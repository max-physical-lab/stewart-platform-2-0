//! What the board reads of the tag spacing, and the one crank-acceleration budget every producer of crank angles plans under.
//!
//! The board (`accel_check`, `firmware/g474/core/fw_admit.c`) takes `v = dq / dt` over each TARGET's tag spacing and reads
//! `|v2 - v1| / ((dt + dt_prev) / 2)` against `FW_ACCEL_LIM`. A producer that steps its velocity by `a * dt` per tag (the pose filter's
//! semi-implicit Euler step: `v += a dt; x += v dt`) is read at `a * 2 rho / (1 + rho)`, `rho = dt / dt_prev`: its own acceleration when the
//! spacing is steady, twice that when a spacing grows without bound. So the acceleration a step may plan is capped by the ratio of the spacing
//! to the one before it (`a_cap`), and the cap leaves room for what the filter does not plan: the trim and switch ramps and the host's f32.
//!
//! `A_G` is that budget, the single owner of the number: `firmware/g474/test/ut_accel_spacing.c` derives it the same way on the firmware side
//! and asserts the board does not fault at it with every term at its worst (`budget_a_g`); `a_g_is_the_firmwares_derivation` below pins the two
//! to one value. The filter must be the LAST stage on the crank angles with the ramps after it: a filter in pose space adds the inverse
//! kinematics' own curvature (`Jdot qdot`) as a fourth term, which is why `PoseFilter` plans against `A_G` through its worst-case Jacobian gains
//! (`engine/modes.rs`, `QDD_BUDGET`).

use crate::fw_cfg::{PLAY_DT, Q_HI_EVEN, Q_LO_EVEN};
use crate::safety::accel::{A_LIM, A_TRIM};

/// The longest span the pose filter steps in one tick (`PoseFilter::step` and `brake`); a longer gap is stepped this much.
pub const FILTER_DT_MAX_S: f64 = 0.005;

/// The room kept under the guard for what no term above names: a rounding of `FW_ACCEL_LIM` compared against, a spacing that the µs wire
/// rounds (`tag_us`), the divided difference's own f64.
pub const MARGIN_DEG_S2: f64 = 50.0;

/// The largest crank angle the board accepts (`FW_Q_LO_EVEN`, `FW_Q_HI_EVEN` of `firmware/g474/core/fw_cfg.h`, the odd legs mirror them).
const Q_MAX_RAD: f64 = if -Q_LO_EVEN > Q_HI_EVEN {
    -Q_LO_EVEN
} else {
    Q_HI_EVEN
};

/// One unit in the last place of an f32 at `Q_MAX_RAD`: a crank angle goes to the board as an f32 (`wire`), and an f32 rounds to the nearest,
/// so the rounding error is at most half of it, alternating in sign from one frame to the next in the worst case.
const Q_ULP_RAD: f64 = {
    let bits = (Q_MAX_RAD as f32).to_bits();
    (f32::from_bits(bits + 1) - f32::from_bits(bits)) as f64
};

/// The board's reading of an f32 rounding error of `+-ulp/2` alternating, at the least spacing the board's extrapolation divides by
/// (`FW_PLAY_DT`): a second difference of `2 ulp`, over `s^2`, in deg/s^2.
pub const F32_WORST_DEG_S2: f64 =
    2.0 * Q_ULP_RAD / (PLAY_DT * PLAY_DT) * (180.0 / std::f64::consts::PI);

/// The crank acceleration the filter may plan, deg/s^2, at a steady spacing: the guard less two ramps (trim and switch, `RAMP_ACC` = 1 rad/s^2
/// each, `A_TRIM` in deg/s^2; the ramp rides on top of the filter at the same sign and is not limited by `rho`, so it is not under `a_cap`), less
/// the f32 rounding at the least spacing, less `MARGIN_DEG_S2`. The board then reads, at a ratio `rho`, at most
/// `A_G + 2 A_TRIM 2rho/(1+rho) + F32/rho`: largest at `rho = 1` for `rho >= 1` (4950 deg/s^2) and 4627 as `rho` grows, under the guard's 5000.
pub const A_G: f64 = A_LIM - 2.0 * A_TRIM - F32_WORST_DEG_S2 - MARGIN_DEG_S2;

/// The most crank acceleration (deg/s^2) a step of `dt` after a step of `dt_prev` may plan, for the board to read at most `A_G`:
/// `A_G (1 + rho) / (2 rho)`. No previous spacing (`dt_prev` not a positive number) is a steady one.
pub fn a_cap(dt: f64, dt_prev: f64) -> f64 {
    let rho = if dt_prev.is_finite() && dt_prev > 0.0 {
        dt / dt_prev
    } else {
        1.0
    };
    A_G * (1.0 + rho) / (2.0 * rho)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fw_cfg::ACCEL_LIM;

    /// The guard's number is the header's: `A_LIM` is typed in `safety/accel.rs` (and `host/safety/accel.py`), `FW_ACCEL_LIM` is read here from
    /// `fw_cfg.h` by `build.rs`; two copies of one threshold agree or the build's tests say so.
    #[test]
    fn the_guard_is_the_firmwares() {
        assert_eq!(A_LIM, ACCEL_LIM);
    }

    /// `A_G` against the derivation written out the way `ut_accel_spacing.c` writes it: the ulp of 2.37 rad is 2^-22 (2.37 is in [2, 4)),
    /// `2 ulp / FW_PLAY_DT^2` rad/s^2, two ramps of 57.2958 deg/s^2, margin 50: 4398.2, the number the firmware test holds from 4390 to 4400.
    #[test]
    fn a_g_is_the_firmwares_derivation() {
        assert!((2.0..4.0).contains(&Q_MAX_RAD), "{Q_MAX_RAD}");
        let ulp = 2.0_f64.powi(-22);
        assert_eq!(Q_ULP_RAD, ulp);
        let f32_worst = 2.0 * ulp / (0.25e-3 * 0.25e-3) * 180.0 / std::f64::consts::PI;
        let a_g = 5000.0 - 2.0 * 180.0 / std::f64::consts::PI - f32_worst - 50.0;
        assert!((A_G - a_g).abs() < 1e-9, "{A_G} {a_g}");
        const { assert!(A_G > 4390.0 && A_G < 4400.0) };
    }

    #[test]
    fn the_cap_is_the_budget_over_the_boards_factor() {
        assert_eq!(a_cap(1.0, 0.0), A_G);
        assert_eq!(a_cap(1.0, 1.0), A_G);
        for rho in [0.0625, 0.25, 1.0, 1.1, 2.5, 16.0] {
            // the board reads a * 2 rho / (1 + rho): at the cap, exactly A_G
            let read = a_cap(rho, 1.0) * 2.0 * rho / (1.0 + rho);
            assert!((read - A_G).abs() < 1e-9, "rho {rho}: {read}");
        }
        assert!(a_cap(16.0, 1.0) > A_G / 2.0);
    }
}
