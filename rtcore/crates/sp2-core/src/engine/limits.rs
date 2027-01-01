//! What the pose filter plans and holds a stream's cranks within (`PoseFilter::follow_with`): the gains it shares the crank budget by, and the most its axes
//! and its cranks may do. A stream certified in a tilt cone gets the cone's own (`TiltRegion::gains`); where any other goes, nobody has said.

use crate::AXES;
use crate::machine::{FILTER_A_MAX, FILTER_GAINS, SPEED_MAX, filter_budget};
use crate::tag_grid::{A_G, V_G};

#[derive(Debug, Clone, Copy)]
pub(crate) struct Limits {
    /// The most any one crank turns per unit of each axis (deg per mm, deg per deg).
    pub(crate) gains: [f64; AXES],
    /// The most each axis is accelerated (mm/s^2, deg/s^2).
    pub(crate) a_max: [f64; AXES],
    /// The crank acceleration the stops are planned within (deg/s^2).
    pub(crate) budget: f64,
    /// The speed at which a crank turns as far as the longest frame may turn it (deg/s).
    pub(crate) speed: f64,
    /// The most each axis moves (mm/s, deg/s).
    pub(crate) v_max: [f64; AXES],
}

impl Limits {
    /// Of a stream with no region, whose spacings are up to `rho_max` times one another. Its gains are only an estimate of those on its way, so a stop
    /// verified at one spacing can read higher at another, and is planned within what `a_cap_at` leaves for the widest change.
    pub(crate) fn near_home(rho_max: f64) -> Self {
        Self {
            gains: FILTER_GAINS,
            a_max: FILTER_A_MAX,
            budget: filter_budget(rho_max),
            speed: f64::INFINITY,
            v_max: SPEED_MAX,
        }
    }

    /// Of a stream in a cone where no crank turns more than `gains`: its stops take the whole of `A_G`, and so does an axis that moves alone.
    pub(crate) fn of_cone(gains: [f64; AXES]) -> Self {
        Self {
            gains,
            a_max: gains.map(|per_unit| A_G / per_unit),
            budget: A_G,
            speed: V_G,
            v_max: [f64::INFINITY; AXES],
        }
    }
}
