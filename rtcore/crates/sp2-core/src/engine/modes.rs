//! Control modes and pre-allocated trajectory player for the 800 Hz tick loop.

use crate::LEGS;

/// Maximum pre-allocated trajectory samples (60 s @ 800 Hz = 48,000 samples, ~2.3 MB).
pub const MAX_TRAJ_SAMPLES: usize = 48_000;

/// Coarse mode label reported in telemetry frames.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum ModeKind {
    Hold = 0,
    Trajectory = 1,
    PoseStream = 2,
    CrankStream = 3,
}

/// Active motion mode inside the real-time core.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ControlMode {
    Hold {
        pose: [f64; LEGS],
    },
    HoldCrank {
        q: [f64; LEGS],
    },
    Trajectory {
        start_t: f64,
        dt: f64,
        len: usize,
        id: u64,
    },
    PoseStream {
        target: [f64; LEGS],
        expires_at: f64,
    },
    CrankStream {
        q_target: [f64; LEGS],
        expires_at: f64,
    },
}

impl ControlMode {
    pub fn kind(self) -> ModeKind {
        match self {
            Self::Hold { .. } | Self::HoldCrank { .. } => ModeKind::Hold,
            Self::Trajectory { .. } => ModeKind::Trajectory,
            Self::PoseStream { .. } => ModeKind::PoseStream,
            Self::CrankStream { .. } => ModeKind::CrankStream,
        }
    }
}

/// Pre-allocated trajectory sample store (loaded outside the hot path, read zero-alloc).
#[derive(Debug, Clone)]
pub struct TrajectoryStore {
    samples: Vec<[f64; LEGS]>,
    len: usize,
    dt: f64,
    id: u64,
}

impl TrajectoryStore {
    pub fn with_capacity(cap: usize) -> Self {
        Self {
            samples: vec![[0.0; LEGS]; cap],
            len: 0,
            dt: 1.0 / 800.0,
            id: 0,
        }
    }

    pub fn capacity(&self) -> usize {
        self.samples.len()
    }

    /// Load a compiled trajectory into the pre-allocated buffer (returns `false` if invalid/too large).
    pub fn load(&mut self, id: u64, dt: f64, poses: &[[f64; LEGS]]) -> bool {
        if poses.is_empty() || poses.len() > self.samples.len() || !(dt > 0.0 && dt.is_finite()) {
            return false;
        }
        for p in poses {
            if !p.iter().all(|v| v.is_finite()) {
                return false;
            }
        }
        self.samples[..poses.len()].copy_from_slice(poses);
        self.len = poses.len();
        self.dt = dt;
        self.id = id;
        true
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    pub fn dt(&self) -> f64 {
        self.dt
    }

    pub fn id(&self) -> u64 {
        self.id
    }

    /// Linearly interpolate pose at elapsed time `elapsed_s`; returns `(pose, finished)`.
    pub fn eval(&self, elapsed_s: f64) -> ([f64; LEGS], bool) {
        if self.len == 0 {
            return ([0.0; LEGS], true);
        }
        if !elapsed_s.is_finite() {
            return (self.samples[0], true);
        }
        if self.len == 1 || elapsed_s <= 0.0 {
            return (self.samples[0], self.len == 1);
        }
        let max_idx = self.len - 1;
        let f = elapsed_s / self.dt;
        if f >= max_idx as f64 {
            return (self.samples[max_idx], true);
        }
        let i = f.floor() as usize;
        let alpha = f - (i as f64);
        let a = self.samples[i];
        let b = self.samples[i + 1];
        let mut out = [0.0; LEGS];
        for k in 0..LEGS {
            out[k] = a[k] + (b[k] - a[k]) * alpha;
        }
        (out, false)
    }
}

/// Commands accepted by the engine from the IPC layer (all `Copy`, zero heap).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum EngineCmd {
    /// Immediate brake-and-hold stop (freezes trim ramp).
    Stop,
    /// Switch cleanly to Hold at current setpoint (no trim freeze).
    Hold,
    /// Start playing the trajectory already staged in `TrajectoryStore`.
    StartTrajectory { start_t: f64 },
    /// Update pose-stream target (from Python 120 Hz Balance or Stream).
    SetPoseTarget { pose: [f64; LEGS], expires_at: f64 },
    /// Update crank-stream target (optional crank-level passthrough).
    SetCrankTarget { q: [f64; LEGS], expires_at: f64 },
    /// Set calibrated zero-error trim target (rad per crank); `None` clears trim.
    SetCalZero(Option<[f64; LEGS]>),
    /// Clear trip latch (allowed only when board is not `On`).
    ClearTrip,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trajectory_store_interpolates_and_completes() {
        let mut store = TrajectoryStore::with_capacity(16);
        let pts = [[0.0; LEGS], [10.0, 0.0, 0.0, 0.0, 0.0, 0.0]];
        assert!(store.load(1, 0.01, &pts));
        let (mid, done) = store.eval(0.005);
        assert!(!done);
        assert!((mid[0] - 5.0).abs() < 1e-12);
        let (end, done) = store.eval(0.02);
        assert!(done);
        assert!((end[0] - 10.0).abs() < 1e-12);
    }
}
