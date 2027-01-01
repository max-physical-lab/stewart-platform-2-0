//! The machine this build plays (`SP2_BUILD_MACHINE`, build.rs): the one seam between the common core and what only one machine has. Each machine gives the
//! same names: `Kinematics` (pose to axis angles and back), `Plant` (what else it keeps and watches), and the numbers the pose filter and the
//! acceleration budget plan with (`FILTER_GAINS`, `FILTER_A_MAX`, `filter_budget`, `REGION_FLOOR`, `q_max_rad`), the speed a stream is held
//! to (`SPEED_MAX`), how far one frame may move an axis (`JUMP_RAD`), what a path is refused for beside reach (`first_over_accel`), what of a stream target is admitted (`admit_pose`) and how a discarded motion is braked (`brake_durations`).

#[cfg(machine = "stewart")]
pub mod stewart;
#[cfg(machine = "stewart")]
pub use stewart::{
    FILTER_A_MAX, FILTER_GAINS, JUMP_RAD, Kinematics, Plant, REGION_FLOOR, SPEED_MAX, admit_pose,
    brake_durations, filter_budget, first_over_accel, q_max_rad,
};

#[cfg(machine = "gimbal")]
pub mod gimbal;
#[cfg(machine = "gimbal")]
pub use gimbal::{
    FILTER_A_MAX, FILTER_GAINS, JUMP_RAD, Kinematics, Plant, REGION_FLOOR, SPEED_MAX, TRAVEL_DEG,
    admit_pose, brake_durations, filter_budget, first_over_accel, q_max_rad,
};
