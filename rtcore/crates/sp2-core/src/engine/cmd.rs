//! What the daemon tells the engine to do: one command, applied between two ticks (`ControlEngine::apply_cmd`).

use crate::AXES;

#[cfg(machine = "stewart")]
use crate::machine::stewart::TiltRegion;

/// Commands accepted by the engine from the IPC layer (all `Copy`, zero heap).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum EngineCmd {
    /// Immediate brake-and-hold stop (freezes trim ramp).
    Stop,
    /// Switch cleanly to Hold at current setpoint (no trim freeze).
    Hold,
    /// Start playing the trajectory `id`: refused unless it is the one staged in `TrajectoryStore`.
    StartTrajectory { id: u64, start_t: f64 },
    /// Update pose-stream target (from Python 120 Hz Balance or Stream).
    SetPoseTarget { pose: [f64; AXES], expires_at: f64 },
    /// The host's next stream is a new one, and the tilt cone it is certified for (`None`: its targets' chords alone). Said once, before its targets;
    /// it ends whatever the stream before was certified for.
    #[cfg(machine = "stewart")]
    StreamRegion(Option<TiltRegion>),
    /// Set calibrated zero-error trim target (rad per crank); `None` clears trim.
    SetCalZero(Option<[f64; AXES]>),
    /// Freeze the trim where it is (a Stop's freeze, #1678), without touching the mode: the Stop
    /// that sends it already held the machine where it stands, so unlike `Stop` it neither brakes
    /// nor re-aims a hold. Thawed by the next accepted motion command, like `Stop`'s freeze.
    FreezeTrim,
}
