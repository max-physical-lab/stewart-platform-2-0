//! The Stewart platform: crank kinematics and backlash (`kin`), the certified stream's region and tube, the moving-gyro alarm.

pub mod gyro;
pub mod kin;
mod plant;
pub mod region;
pub mod tube;

pub use gyro::{GyroAlarm, GyroTrip, ImuFeed};
pub use kin::{CrankIK as Kinematics, LashIK as Lash, LegGeom};
pub use plant::{FAR_S, FK_SEEDS, Plant, solve_fk_seeded};
pub use region::{TiltRegion, TiltRegion as Region};
pub use tube::Tube;

use crate::AXES;
use crate::engine::crank_check::CrankMap;
use crate::engine::{StatusSnapshot, TrajectoryStore};
use crate::fw_cfg::{ACCEL_LIM, ENDLESS, Q_HI, Q_LO};
use crate::machine::OverLimit;
use crate::safety::accel::JUMP_PER_TICK_RAD;
use crate::tag_grid::{A_G, a_budget, a_cap_at};
use kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, wrap};

const _: () = assert!(
    !ENDLESS,
    "the Stewart's seam is written for cranks with ends"
);

/// A stream can be certified for a region: the tilt cone.
pub const HAS_REGION: bool = true;
/// Why a cone that `Region::new` does not take is refused.
pub const NO_CONE: &str = "cone: not a tilt cone";

impl ImuFeed {
    /// What an AUX line says of the plate IMU; `None`: nothing.
    pub fn read(text: &str, rx_link_s: Option<f64>) -> Option<Self> {
        crate::imu::parse(text).and_then(|line| Self::of(line, rx_link_s))
    }
}

/// The gains of a stream with no region: those near home, not a bound over the motion space.
pub const FILTER_GAINS: [f64; AXES] = [0.50, 0.50, 0.50, 2.60, 2.60, 2.60]; // deg/mm and deg/deg
pub const FILTER_A_MAX: [f64; AXES] = [4500.0, 4500.0, 4500.0, 900.0, 900.0, 900.0]; // mm/s² and deg/s²

/// How far outside its region the filter's stop may stand (mm).
pub const REGION_FLOOR: f64 = tube::AIM_MM;

/// The crank acceleration a stream with no region is stopped within: its gains are only an estimate of those on its way, so a stop verified at one
/// spacing can read higher at another, and is planned within what `a_cap_at` leaves for the widest change.
pub fn filter_budget(rho_max: f64) -> f64 {
    a_cap_at(rho_max)
}

/// The farthest from zero an axis is ever commanded (rad): the board's envelope.
pub const fn q_max_rad(i: usize) -> f64 {
    if -Q_LO[i] > Q_HI[i] {
        -Q_LO[i]
    } else {
        Q_HI[i]
    }
}

impl CrankMap for CrankIK {
    fn cranks(&self, pose: &[f64; AXES]) -> Option<[f64; AXES]> {
        let (q, ok) = self.reach(pose, None, None);
        (ok.iter().all(|&b| b) && q.iter().all(|v| v.is_finite())).then_some(q)
    }
}

impl CrankIK {
    /// The way from one crank angle to another: a crank's angle is its angle whatever the turn.
    pub fn gap(difference: f64) -> f64 {
        wrap(difference)
    }

    /// Whether the cranks `q` have a pose, sought from `guess`.
    pub fn closes(&self, q: &[f64; AXES], guess: &[f64; AXES]) -> bool {
        self.forward(q, guess, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_ok()
    }
}

/// No cap beside the budget's: the plate's travel is too short for a crank to reach the jump guard.
pub const SPEED_MAX: [f64; AXES] = [f64::INFINITY; AXES];

/// Every crank stops together, the fastest at the spacing-ratio cap, so the board reads at most `A_G` of the brake at any spacing in the window
/// (`tag_grid`).
pub fn brake_durations(v0: &[f64; AXES], rho: f64) -> [f64; AXES] {
    let vmax_deg = v0.iter().map(|v| v.abs().to_degrees()).fold(0.0, f64::max);
    [vmax_deg / a_cap_at(rho).min(A_G); AXES]
}

pub const JUMP_RAD: [f64; AXES] = [JUMP_PER_TICK_RAD; AXES];

/// Each crank's guard limit less the ramps, the wire's rounding at its travel and the margin (`a_budget`).
pub const ACCEL_BUDGET: [f64; AXES] = {
    let mut of = [0.0; AXES];
    let mut i = 0;
    while i < AXES {
        of[i] = a_budget(ACCEL_LIM[i], q_max_rad(i));
        i += 1;
    }
    of
};

/// A crank angle goes on the wire as it is.
pub fn wire_rad(q: f64) -> f64 {
    q
}

/// A crank does not turn around: its reads are its angles.
#[derive(Debug, Clone, Copy, Default)]
pub struct Unwrap;

impl Unwrap {
    pub fn status(&mut self, st: StatusSnapshot) -> StatusSnapshot {
        st
    }
}

/// Nothing beside reach is judged at an upload: the host's plans are certified against the plate.
pub fn first_over_limit(
    _traj: &TrajectoryStore,
    _rate_hz: f64,
    _ticks: std::ops::Range<u64>,
) -> Option<(f64, usize, OverLimit)> {
    None
}
