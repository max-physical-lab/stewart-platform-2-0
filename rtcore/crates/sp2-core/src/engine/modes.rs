//! Control modes of the 800 Hz tick loop.

use crate::AXES;

/// Coarse mode label reported in telemetry frames.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum ModeKind {
    Hold = 0,
    Trajectory = 1,
    PoseStream = 2,
}

/// Active motion mode inside the real-time core.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ControlMode {
    Hold {
        pose: [f64; AXES],
    },
    PoseBrake,
    Trajectory {
        start_t: f64,
        dt: f64,
        len: usize,
        id: u64,
    },
    PoseStream {
        target: [f64; AXES],
        expires_at: f64,
    },
    /// Braking a trajectory in crank space (`tick.rs`): a trajectory has no pose-filter velocity to brake
    /// with, so a Hold that froze its setpoint dropped the commanded crank speed to zero in one tick and the
    /// accel guard read v/dt on the stop itself (#1684). From `q0` at `t0` along `v0` (rad/s), decelerating
    /// linearly to rest over `dur`, then `CrankHold` at the final cranks.
    CrankBrake {
        q0: [f64; AXES],
        v0: [f64; AXES],
        t0: f64,
        dur: [f64; AXES],
    },
    /// A finished crank brake: holds the brake's final cranks exactly, in crank space. Ending the brake
    /// into `Hold{FK(q)}` would re-solve IK on the next tick and step by the FK->IK round-trip residual,
    /// so the end state is this mode instead — counted as a Hold everywhere a Hold is required, and new
    /// motion is accepted from it (unlike the still-running `CrankBrake`).
    CrankHold {
        q: [f64; AXES],
    },
}

impl ControlMode {
    pub fn kind(self) -> ModeKind {
        match self {
            Self::Hold { .. }
            | Self::PoseBrake
            | Self::CrankBrake { .. }
            | Self::CrankHold { .. } => ModeKind::Hold,
            Self::Trajectory { .. } => ModeKind::Trajectory,
            Self::PoseStream { .. } => ModeKind::PoseStream,
        }
    }
}
