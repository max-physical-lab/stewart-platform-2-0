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
    PoseBrake,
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
            Self::Hold { .. } | Self::HoldCrank { .. } | Self::PoseBrake => ModeKind::Hold,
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
    /// The second derivatives of the spline through `samples`, per sample interval squared (`spline_curvature`, solved off the real-time
    /// thread and handed to `load`; `eval` reads them).
    curv: Vec<[f64; LEGS]>,
    len: usize,
    dt: f64,
    id: u64,
}

impl TrajectoryStore {
    pub fn with_capacity(cap: usize) -> Self {
        Self {
            samples: vec![[0.0; LEGS]; cap],
            curv: vec![[0.0; LEGS]; cap],
            len: 0,
            dt: 1.0 / 800.0,
            id: 0,
        }
    }

    pub fn capacity(&self) -> usize {
        self.samples.len()
    }

    /// Load a compiled trajectory into the pre-allocated buffer (returns `false` if invalid/too large). `curv` is `spline_curvature(poses)`,
    /// computed by the caller off the real-time thread: this call only copies, so a load costs the tick no more than a copy of the samples.
    pub fn load(&mut self, id: u64, dt: f64, poses: &[[f64; LEGS]], curv: &[[f64; LEGS]]) -> bool {
        if poses.is_empty()
            || poses.len() > self.samples.len()
            || curv.len() != poses.len()
            || !(dt > 0.0 && dt.is_finite())
        {
            return false;
        }
        for p in poses.iter().chain(curv) {
            if !p.iter().all(|v| v.is_finite()) {
                return false;
            }
        }
        self.samples[..poses.len()].copy_from_slice(poses);
        self.curv[..poses.len()].copy_from_slice(curv);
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

    pub(super) fn discard(&mut self) {
        self.len = 0;
    }

    pub fn dt(&self) -> f64 {
        self.dt
    }

    pub fn id(&self) -> u64 {
        self.id
    }

    /// The plan's pose at elapsed time `elapsed_s`; returns `(pose, finished)`.
    ///
    /// The cubic spline through the stored samples (`fit`): pose, slope and acceleration are continuous at every sample. The board differences
    /// the poses it is sent twice over the tag spacings (`accel_check`, `firmware/g474/core/fw_admit.c`): a polyline between the samples has a
    /// slope step `a * dt_store` at every knot, and a window across one reads `a * dt_store / s` for a tag spacing `s`: 4x the plan's own
    /// acceleration for a 75 s plan stored at 5 ms and ticked at 1.25 ms, 6.4x for a 120 s plan (`tests/trajectory_reading.rs`,
    /// max-physical-lab/stewart-platform-2-0#1488). A curve with only a continuous slope (Catmull-Rom) still reads up to 19 % over a smooth
    /// plan at a quarter of the stored spacing; the spline reads the plan's own acceleration at any spacing.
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
        let u = f - (i as f64);
        let v = 1.0 - u;
        let (p0, p1, m0, m1) = (
            &self.samples[i],
            &self.samples[i + 1],
            &self.curv[i],
            &self.curv[i + 1],
        );
        let (cu, cv) = ((u * u * u - u) / 6.0, (v * v * v - v) / 6.0);
        let mut out = [0.0; LEGS];
        for k in 0..LEGS {
            out[k] = v * p0[k] + u * p1[k] + cu * m1[k] + cv * m0[k];
        }
        (out, false)
    }
}

/// The not-a-knot cubic spline through the samples (the host's own plans are cubic splines: host/routines/model.py), as its second
/// derivatives. Not-a-knot makes the third derivative continuous across the second and the second-to-last sample, so any cubic is
/// reproduced exactly, ends included: a plan that ends in an acceleration is not given a velocity step there by the interpolation.
/// In sample units the interior rows are `M[i-1] + 4 M[i] + M[i+1] = 6 (p[i-1] - 2 p[i] + p[i+1])`; the end conditions
/// `M[0] = 2 M[1] - M[2]` and `M[n-1] = 2 M[n-2] - M[n-3]` make `M[1]` and `M[n-2]` alone in their rows, and the rest is a tridiagonal solve
/// (about 1e6 flops for a 15,001-sample plan: it allocates and runs where the plan is staged, never on the real-time tick).
pub fn spline_curvature(p: &[[f64; LEGS]]) -> Vec<[f64; LEGS]> {
    let n = p.len();
    let mut m = vec![[0.0; LEGS]; n];
    if n < 3 {
        return m;
    }
    let d = |i: usize, k: usize| 6.0 * (p[i - 1][k] - 2.0 * p[i][k] + p[i + 1][k]);
    if n == 3 {
        for k in 0..LEGS {
            let second = d(1, k) / 6.0;
            for row in &mut m {
                row[k] = second;
            }
        }
        return m;
    }
    let mut fac = vec![0.0; n];
    for k in 0..LEGS {
        m[1][k] = d(1, k) / 6.0;
        m[n - 2][k] = d(n - 2, k) / 6.0;
        // The unknowns M[2..=n-3]: forward elimination (the diagonal is 4, the off-diagonals 1), then back substitution.
        let unknowns = n - 4;
        for j in 0..unknowns {
            let i = j + 2;
            let mut rhs = d(i, k);
            if i == 2 {
                rhs -= m[1][k];
            }
            if i == n - 3 {
                rhs -= m[n - 2][k];
            }
            let (prev_fac, prev_rhs) = if j == 0 {
                (0.0, 0.0)
            } else {
                (fac[j - 1], m[i - 1][k])
            };
            let denom = 4.0 - prev_fac;
            fac[j] = 1.0 / denom;
            m[i][k] = (rhs - prev_rhs) / denom;
        }
        for j in (0..unknowns.saturating_sub(1)).rev() {
            let i = j + 2;
            m[i][k] -= fac[j] * m[i + 1][k];
        }
        m[0][k] = 2.0 * m[1][k] - m[2][k];
        m[n - 1][k] = 2.0 * m[n - 2][k] - m[n - 3][k];
    }
    m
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

/// Critically damped, acceleration-limited 2nd-order pose tracker for 120 Hz `PoseStream`
/// updates so 800 Hz execution stays C1-smooth and never trips the 5,000 deg/s² crank guard.
#[derive(Debug, Clone, Copy)]
pub struct PoseFilter {
    pub x: [f64; LEGS],
    pub v: [f64; LEGS],
}

const STREAM_OMEGA: f64 = 135.0; // rad/s (~21 Hz bandwidth)
const STREAM_A_MAX: [f64; LEGS] = [4500.0, 4500.0, 4500.0, 900.0, 900.0, 900.0]; // mm/s² and deg/s²

impl Default for PoseFilter {
    fn default() -> Self {
        Self::new()
    }
}

impl PoseFilter {
    pub fn new() -> Self {
        Self {
            x: [0.0; LEGS],
            v: [0.0; LEGS],
        }
    }

    pub fn reset(&mut self, pose: [f64; LEGS]) {
        self.x = pose;
        self.v = [0.0; LEGS];
    }

    pub fn is_moving(&self) -> bool {
        self.v.iter().any(|&v| v.abs() > 1e-3)
    }

    pub fn step(&mut self, target: &[f64; LEGS], dt: f64) -> [f64; LEGS] {
        if !dt.is_finite() || dt <= 0.0 {
            return self.x;
        }
        let dt = dt.min(0.005);
        let mut acc = [0.0; LEGS];
        for i in 0..LEGS {
            if !target[i].is_finite() {
                continue;
            }
            let a_max = STREAM_A_MAX[i];
            let e = target[i] - self.x[i];
            let v = self.v[i];
            // Exact discrete-time stopping-velocity envelope for semi-implicit Euler:
            // stops at target within a_max with zero overshoot and zero chattering.
            let adt = a_max * dt;
            let v_cap = 0.5 * (-adt + (adt * adt + 8.0 * a_max * e.abs()).sqrt());
            let v_env = e.signum() * v_cap;
            let a_pd =
                (STREAM_OMEGA * STREAM_OMEGA * e - 2.0 * STREAM_OMEGA * v).clamp(-a_max, a_max);
            let v_pd = v + a_pd * dt;
            let v_target = if e >= 0.0 {
                v_pd.min(v_env)
            } else {
                v_pd.max(v_env)
            };
            acc[i] = ((v_target - v) / dt).clamp(-a_max, a_max);
        }
        // Combined 6-DOF crank-acceleration budget (worst-case Jacobian gains ~0.50 deg/mm,
        // ~2.60 deg/deg) so simultaneous multi-axis stream updates never trip the 5,000 deg/s² guard.
        const QDD_BUDGET: f64 = 3600.0;
        let qdd_est = 0.50 * (acc[0].abs() + acc[1].abs() + acc[2].abs())
            + 2.60 * (acc[3].abs() + acc[4].abs() + acc[5].abs());
        let scale = if qdd_est > QDD_BUDGET {
            QDD_BUDGET / qdd_est
        } else {
            1.0
        };
        for i in 0..LEGS {
            self.v[i] += acc[i] * scale * dt;
            self.x[i] += self.v[i] * dt;
        }
        self.x
    }

    /// Smoothly decelerate velocity to zero within `STREAM_A_MAX`; returns `(pose, stopped)`.
    pub fn brake(&mut self, dt: f64) -> ([f64; LEGS], bool) {
        if !dt.is_finite() || dt <= 0.0 {
            return (self.x, !self.is_moving());
        }
        let dt = dt.min(0.005);
        let mut moving = false;
        for i in 0..LEGS {
            let dv = STREAM_A_MAX[i] * dt;
            if self.v[i].abs() <= dv {
                self.v[i] = 0.0;
            } else {
                self.v[i] -= self.v[i].signum() * dv;
                moving = true;
            }
            self.x[i] += self.v[i] * dt;
        }
        (self.x, !moving)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `load` is a copy: the spline is solved by the caller (`spline_curvature`, where the plan is staged), never on the real-time tick, so a
    /// staged plan without its solve is refused rather than solved there (max-physical-lab/stewart-platform-2-0#1488).
    #[test]
    fn load_only_copies_and_refuses_a_plan_without_its_solve() {
        let mut store = TrajectoryStore::with_capacity(MAX_TRAJ_SAMPLES);
        let pts: Vec<[f64; LEGS]> = (0..MAX_TRAJ_SAMPLES)
            .map(|k| [0.001 * k as f64, 0.0, 0.0, 0.0, 0.0, 0.0])
            .collect();
        let curv = spline_curvature(&pts);
        assert_eq!(curv.len(), pts.len());
        assert!(store.load(1, 0.001, &pts, &curv));
        assert!(!store.load(2, 0.001, &pts, &curv[1..]));
        assert!(!store.load(3, 0.001, &pts, &[]));
        let mut nan = curv.clone();
        nan[5][0] = f64::NAN;
        assert!(!store.load(4, 0.001, &pts, &nan));
        assert_eq!(store.id(), 1);
    }

    #[test]
    fn trajectory_store_interpolates_and_completes() {
        let mut store = TrajectoryStore::with_capacity(16);
        let pts = [[0.0; LEGS], [10.0, 0.0, 0.0, 0.0, 0.0, 0.0]];
        assert!(store.load(1, 0.01, &pts, &spline_curvature(&pts)));
        let (mid, done) = store.eval(0.005);
        assert!(!done);
        assert!((mid[0] - 5.0).abs() < 1e-12);
        let (end, done) = store.eval(0.02);
        assert!(done);
        assert!((end[0] - 10.0).abs() < 1e-12);
    }
}
