//! The pan-tilt gimbal: its pose is its two axis angles (deg), so its kinematics is that identity (`kin`), and it keeps nothing beside the engine's
//! command (`plant`): no region or tube, no watcher, no backlash model.

mod kin;
mod plant;
mod wire;

pub use kin::Kinematics;
pub use plant::{ImuFeed, Lash, Plant, Region};
pub use wire::{Unwrap, wire_rad};

use crate::AXES;
use crate::HOST_HZ;
use crate::engine::TrajectoryStore;
use crate::fw_cfg::{ACCEL, ENDLESS};
use crate::machine::OverLimit;
use crate::safety::RAMP;
use crate::safety::accel::A_TRIM;
use crate::safety::turnjump::v_max_rad_s;
use crate::tag_grid::{A_AXIS, A_G, MARGIN_DEG_S2, a_cap_at};

pub const HAS_REGION: bool = false;
pub const NO_CONE: &str = "cone: the gimbal has no plate region";

/// An axis turns one degree per degree of its pose.
pub const FILTER_GAINS: [f64; AXES] = [1.0; AXES];

const _: () = assert!(
    ENDLESS,
    "the gimbal's seam is written for axes that turn without limit"
);

/// What each axis' own motion may be planned at (deg/s^2): what it follows, less the two ramps that add to it and the margin. The wire's
/// rounding is the guard's to allow (`FW_ACCEL_LIM_OF`), not the motion's.
pub const ACCEL_BUDGET: [f64; AXES] = [budget(0), budget(1)];

const fn budget(i: usize) -> f64 {
    ACCEL[i] - 2.0 * A_TRIM - MARGIN_DEG_S2
}

pub const FILTER_A_MAX: [f64; AXES] = ACCEL_BUDGET;

/// No region.
pub const REGION_FLOOR: f64 = 0.0;

/// Every axis' whole acceleration at once, so that neither waits for the other, less what a spacing of ratio `rho_max` takes (`a_cap_at`).
pub fn filter_budget(rho_max: f64) -> f64 {
    FILTER_A_MAX.iter().sum::<f64>() * (a_cap_at(rho_max) / A_G)
}

/// How many periods late a tick may be and still move an axis at its drive speed without being a jump.
const LATE_TICKS: f64 = 2.0;

/// Each axis' drive speed (deg/s).
pub const SPEED_MAX: [f64; AXES] = [
    v_max_rad_s(0) * 180.0 / std::f64::consts::PI,
    v_max_rad_s(1) * 180.0 / std::f64::consts::PI,
];

/// The most one frame moves an axis (rad): `LATE_TICKS` periods at its drive speed, with the trim's and the source switch's ramps on top.
pub const JUMP_RAD: [f64; AXES] = [jump_rad(0), jump_rad(1)];

const fn jump_rad(i: usize) -> f64 {
    (v_max_rad_s(i) + 2.0 * RAMP) * LATE_TICKS / HOST_HZ
}

/// Each axis stops on its own, at its own budget.
pub fn brake_durations(v0: &[f64; AXES], _rho: f64) -> [f64; AXES] {
    core::array::from_fn(|i| v0[i].abs().to_degrees() / ACCEL_BUDGET[i])
}

/// The fastest a move may be planned (deg/s): the drive's speed less what the trim's and the source switch's ramps add to it.
const PLAN_SPEED: [f64; AXES] = [
    SPEED_MAX[0] - 2.0 * RAMP * 180.0 / std::f64::consts::PI,
    SPEED_MAX[1] - 2.0 * RAMP * 180.0 / std::f64::consts::PI,
];

/// The first tick in `ticks` at which playing `traj` at `rate_hz`, from rest and back to rest, asks an axis for more than a move may be
/// planned at, in speed (`PLAN_SPEED`) or acceleration (`A_AXIS`, the same second difference the guard reads): the time (s), the axis and
/// which.
pub fn first_over_limit(
    traj: &TrajectoryStore,
    rate_hz: f64,
    ticks: std::ops::Range<u64>,
) -> Option<(f64, usize, OverLimit)> {
    let h = 1.0 / rate_hz;
    // A path ending between two ticks while moving stops dead at the tick after: that one is judged with the last slice.
    let past = u64::from(ticks.end == traj.ticks(rate_hz));
    let ticks = ticks.start..ticks.end + past;
    let at = |k: f64| traj.eval(k * h).0;
    ticks.into_iter().find_map(|k| {
        let k = k as f64;
        let (before, here, after) = (at(k - 1.0), at(k), at(k + 1.0));
        (0..AXES).find_map(|i| {
            let speed = (after[i] - here[i]).abs() / h;
            let accel = (after[i] - 2.0 * here[i] + before[i]).abs() / (h * h);
            let over = if speed > PLAN_SPEED[i] * (1.0 + 1e-6) {
                OverLimit::Speed
            } else if accel > A_AXIS[i] * (1.0 + 1e-6) {
                OverLimit::Acceleration
            } else {
                return None;
            };
            Some((k * h, i, over))
        })
    })
}
