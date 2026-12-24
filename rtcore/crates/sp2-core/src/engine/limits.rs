//! What the pose filter plans and holds a stream's cranks within (`PoseFilter::follow_with`): the gains it shares the crank budget by, and the most its axes
//! and its cranks may do. A stream certified in a tilt cone gets the cone's own (`TiltRegion::gains`); where any other goes, nobody has said.

use crate::LEGS;
use crate::tag_grid::{A_G, V_G, a_cap_at};

/// The gains of a stream with no region: those near home, not a bound over the motion space.
pub(super) const GAINS_NEAR_HOME: [f64; LEGS] = [0.50, 0.50, 0.50, 2.60, 2.60, 2.60]; // deg/mm and deg/deg
pub(super) const STREAM_A_MAX: [f64; LEGS] = [4500.0, 4500.0, 4500.0, 900.0, 900.0, 900.0]; // mm/s² and deg/s²

#[derive(Debug, Clone, Copy)]
pub(super) struct Limits {
    /// The most any one crank turns per unit of each axis (deg per mm, deg per deg).
    pub(super) gains: [f64; LEGS],
    /// The most each axis is accelerated (mm/s^2, deg/s^2).
    pub(super) a_max: [f64; LEGS],
    /// The crank acceleration the stops are planned within (deg/s^2).
    pub(super) budget: f64,
    /// The speed at which a crank turns as far as the longest frame may turn it (deg/s).
    pub(super) speed: f64,
}

impl Limits {
    /// Of a stream with no region, whose spacings are up to `rho_max` times one another. Its gains are only an estimate of those on its way, so a stop
    /// verified at one spacing can read higher at another, and is planned within what `a_cap_at` leaves for the widest change.
    pub(super) fn near_home(rho_max: f64) -> Self {
        Self {
            gains: GAINS_NEAR_HOME,
            a_max: STREAM_A_MAX,
            budget: a_cap_at(rho_max),
            speed: f64::INFINITY,
        }
    }

    /// Of a stream in a cone where no crank turns more than `gains`: its stops take the whole of `A_G`, and so does an axis that moves alone.
    pub(super) fn of_cone(gains: [f64; LEGS]) -> Self {
        Self {
            gains,
            a_max: gains.map(|per_unit| A_G / per_unit),
            budget: A_G,
            speed: V_G,
        }
    }
}
