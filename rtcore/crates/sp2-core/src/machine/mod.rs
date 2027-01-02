//! The machine this build plays (`SP2_BUILD_MACHINE`, build.rs): the one seam between the common core and what only one machine has. Each machine gives the
//! same names: `Kinematics` (pose to axis angles and back), `Plant` (what else it keeps and watches), the numbers the pose filter and the
//! acceleration budget plan with (`FILTER_GAINS`, `FILTER_A_MAX`, `filter_budget`, `REGION_FLOOR`, `ACCEL_BUDGET`), the speed a stream is
//! held to (`SPEED_MAX`), how far one frame may move an axis (`JUMP_RAD`), how a discarded motion is braked (`brake_durations`), what a
//! path is refused for beside reach (`first_over_limit`, which of `OverLimit`), and how an angle crosses the wire (`wire_rad`, `Unwrap`).

/// What a path asks of an axis beyond what it has (`first_over_limit`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OverLimit {
    Speed,
    Acceleration,
}

#[cfg(machine = "stewart")]
pub mod stewart;
#[cfg(machine = "stewart")]
pub use stewart::{
    ACCEL_BUDGET, FILTER_A_MAX, FILTER_GAINS, JUMP_RAD, Kinematics, Plant, REGION_FLOOR, SPEED_MAX,
    Unwrap, brake_durations, filter_budget, first_over_limit, q_max_rad, wire_rad,
};

#[cfg(machine = "gimbal")]
pub mod gimbal;
#[cfg(machine = "gimbal")]
pub use gimbal::{
    ACCEL_BUDGET, FILTER_A_MAX, FILTER_GAINS, JUMP_RAD, Kinematics, Plant, REGION_FLOOR, SPEED_MAX,
    Unwrap, brake_durations, filter_budget, first_over_limit, wire_rad,
};
