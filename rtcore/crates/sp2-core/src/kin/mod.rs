//! Platform kinematics: closed-form RUS crank IK, analytic Jacobian, Newton FK, and backlash.

pub mod crank;
pub mod lash;
pub mod rot;

pub use crank::{
    CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, KinError, LegGeom, SAME_POSE, ZERO_POSE,
};
pub use lash::{BAND, LashIK, static_load};
pub use rot::{DEG, euler_rpy, rpy_matrix, solve_6x6, wrap};
