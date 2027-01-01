//! Real-time control engine: explicit finite state machine, modes, and 800 Hz tick.

pub mod cmd;
pub mod crank_check;
pub(crate) mod limits;
pub mod modes;
pub mod pose_filter;
pub mod report;
pub mod state;
pub mod tick;
pub mod trajectory;
pub mod trim;

pub use cmd::EngineCmd;
pub use modes::{ControlMode, ModeKind};
pub use pose_filter::PoseFilter;
pub use report::{Blind, BlindNote, GyroState, TubeExit};
pub use state::{
    AGE_MAX_S, Abandon, Abandoned, EncoderReading, FW_USB_QUIET_S, MachineState, StatusSnapshot,
};
pub use tick::{ControlEngine, TickInput, TickOutput};
pub use trajectory::{MAX_TRAJ_SAMPLES, TrajectoryStore, spline_curvature};
pub use trim::TrimState;
