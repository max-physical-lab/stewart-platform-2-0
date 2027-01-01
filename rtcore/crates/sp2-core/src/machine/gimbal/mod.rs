//! The pan-tilt gimbal: its pose is its two axis angles (deg), so its kinematics is that identity (`kin`), and it keeps nothing beside the engine's
//! command (`plant`): no region or tube, no watcher, no backlash model.

mod kin;
mod plant;

pub use kin::{Kinematics, TRAVEL_DEG};
pub use plant::Plant;

use crate::AXES;
use crate::HOST_HZ;
use crate::engine::TrajectoryStore;
use crate::fw_cfg::ACCEL_LIM;
use crate::safety::RAMP;
use crate::safety::accel::A_TRIM;
use crate::safety::turnjump::v_max_rad_s;
use crate::tag_grid::{A_AXIS, A_G, MARGIN_DEG_S2, a_cap_at};

/// An axis turns one degree per degree of its pose.
pub const FILTER_GAINS: [f64; AXES] = [1.0; AXES];

/// Each axis under its own guard, not the slower one's (deg/s^2).
pub const FILTER_A_MAX: [f64; AXES] = A_AXIS;

/// No region.
pub const REGION_FLOOR: f64 = 0.0;

/// Every axis' whole acceleration at once, so that neither waits for the other, less what a spacing of ratio `rho_max` takes (`a_cap_at`).
pub fn filter_budget(rho_max: f64) -> f64 {
    FILTER_A_MAX.iter().sum::<f64>() * (a_cap_at(rho_max) / A_G)
}

/// The farthest from zero an axis is ever commanded (rad): the host's own travel bound (`TRAVEL_DEG`), not the board's envelope, which is
/// centred where the drive powered up.
pub const fn q_max_rad(i: usize) -> f64 {
    TRAVEL_DEG[i] * std::f64::consts::PI / 180.0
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

/// A target past the travel is the travel's edge: that axis brakes to it, and holds back no other.
pub fn admit_pose(ik: &Kinematics, pose: [f64; AXES]) -> [f64; AXES] {
    let (lo, hi) = ik.travel();
    core::array::from_fn(|i| pose[i].clamp(lo[i], hi[i]))
}

/// Each axis stops on its own, at the rate a planned move may assume (`A_AXIS`): from any state of a move that keeps within it and ends inside
/// the travel, that stop ends inside too. Where less is left to the travel's edge, as fast as that takes, up to the guard less the ramps and the margin
/// (the room the wire's rounding is given is spent here).
pub fn brake_durations(
    ik: &Kinematics,
    q0: &[f64; AXES],
    v0: &[f64; AXES],
    _rho: f64,
) -> [f64; AXES] {
    let (lo, hi) = ik.travel();
    core::array::from_fn(|i| {
        let v = v0[i].to_degrees();
        if v == 0.0 {
            return 0.0;
        }
        let edge = if v > 0.0 { hi[i] } else { lo[i] };
        let room = ((edge - q0[i].to_degrees()) * v.signum()).max(0.0);
        let hard = ACCEL_LIM[i] - 2.0 * A_TRIM - MARGIN_DEG_S2;
        let rate = (v * v / (2.0 * room)).clamp(A_AXIS[i], hard);
        v.abs() / rate
    })
}

/// The first tick in `ticks` at which playing `traj` at `rate_hz`, from rest and back to rest, asks an axis for more than a move may be
/// planned at (`A_AXIS`): the time (s) and the axis. It is the same second difference the guard reads.
pub fn first_over_accel(
    traj: &TrajectoryStore,
    rate_hz: f64,
    ticks: std::ops::Range<u64>,
) -> Option<(f64, usize)> {
    let h = 1.0 / rate_hz;
    let at = |k: f64| traj.eval(k * h).0;
    ticks.into_iter().find_map(|k| {
        let k = k as f64;
        let (before, here, after) = (at(k - 1.0), at(k), at(k + 1.0));
        (0..AXES)
            .find(|&i| {
                (after[i] - 2.0 * here[i] + before[i]).abs() / (h * h) > A_AXIS[i] * (1.0 + 1e-6)
            })
            .map(|i| (k * h, i))
    })
}
