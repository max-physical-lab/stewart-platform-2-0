//! Runtime safety guards, trim ramp, and source-switch continuity.

pub mod accel;
pub mod level;
pub mod switch;
pub mod turnjump;

pub use accel::{
    A_LIM, A_PLAN, A_TRIM, AccelGuard, ENABLE_GAP_RAD, GuardTrip, JUMP_PER_TICK_RAD, check_jump,
    guard_reading, plannable, within,
};
pub use level::{RAMP, RAMP_ACC, ramp, settle};
pub use switch::{SWITCH_MAX, SourceLabel, SourceSwitch, SwitchEvent};
