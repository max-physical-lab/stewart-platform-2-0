//! Real-time control engine: explicit finite state machine, modes, and 800 Hz tick.

pub mod cmd;
pub mod crank_check;
pub mod gyro;
pub mod modes;
pub mod region;
pub mod state;
pub mod tick;
pub mod trim;
pub mod tube;
pub mod xp;

pub use cmd::EngineCmd;
pub use gyro::{BlindNote, GyroAlarm, GyroState, GyroTrip, ImuFeed};
pub use modes::{
    ControlMode, MAX_TRAJ_SAMPLES, ModeKind, PoseFilter, TrajectoryStore, spline_curvature,
};
pub use region::TiltRegion;
pub use state::{
    AGE_MAX_S, Abandon, Abandoned, EncoderReading, FW_USB_QUIET_S, HISTORY_LEN, MachineState,
    SetpointHistory, StatusSnapshot,
};
pub use tick::{ControlEngine, TickInput, TickOutput};
pub use trim::TrimState;
pub use tube::{Tube, TubeExit};
