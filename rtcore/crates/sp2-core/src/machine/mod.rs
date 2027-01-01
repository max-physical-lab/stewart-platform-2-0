//! The machine this build plays (`SP2_MACHINE`, build.rs): the one seam between the common core and what only one machine has. Each machine gives the
//! same names: `Kinematics` (pose to axis angles and back), `Plant` (what else it keeps and watches), and the numbers the pose filter and the
//! acceleration budget plan with (`FILTER_GAINS`, `FILTER_A_MAX`, `filter_budget`, `REGION_FLOOR`, `q_max_rad`).

#[cfg(machine = "stewart")]
pub mod stewart;
#[cfg(machine = "stewart")]
pub use stewart::{
    FILTER_A_MAX, FILTER_GAINS, Kinematics, Plant, REGION_FLOOR, filter_budget, q_max_rad,
};

#[cfg(machine = "gimbal")]
pub mod gimbal;
#[cfg(machine = "gimbal")]
pub use gimbal::{
    FILTER_A_MAX, FILTER_GAINS, Kinematics, Plant, REGION_FLOOR, filter_budget, q_max_rad,
};
