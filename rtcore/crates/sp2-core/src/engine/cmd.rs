//! What the daemon tells the engine to do: one command, applied between two ticks (`ControlEngine::apply_cmd`).

use crate::LEGS;

use super::region::TiltRegion;

/// Commands accepted by the engine from the IPC layer (all `Copy`, zero heap).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum EngineCmd {
    /// Immediate brake-and-hold stop (freezes trim ramp).
    Stop,
    /// Switch cleanly to Hold at current setpoint (no trim freeze).
    Hold,
    /// Start playing the trajectory `id`: refused unless it is the one staged in `TrajectoryStore`.
    StartTrajectory { id: u64, start_t: f64 },
    /// Pose, receipt-based expiry and the exposure it answers (link s, None without feedback).
    SetPoseTarget {
        pose: [f64; LEGS],
        expires_at: f64,
        exposure_s: Option<f64>,
    },
    /// The host's next stream is a new one, and the tilt cone it is certified for (`None`: its targets' chords alone). Said once, before its targets;
    /// it ends whatever the stream before was certified for.
    StreamRegion(Option<TiltRegion>),
    /// Set calibrated zero-error trim target (rad per crank); `None` clears trim.
    SetCalZero(Option<[f64; LEGS]>),
    /// Freeze the trim where it is (a Stop's freeze, #1678), without touching the mode: the Stop
    /// that sends it already held the machine where it stands, so unlike `Stop` it neither brakes
    /// nor re-aims a hold. Thawed by the next accepted motion command, like `Stop`'s freeze.
    FreezeTrim,
}
