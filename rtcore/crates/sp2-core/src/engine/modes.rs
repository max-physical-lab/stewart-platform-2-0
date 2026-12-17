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

    pub(super) fn discard(&mut self) {
        self.len = 0;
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

/// Critically damped, acceleration-limited 2nd-order pose tracker for 120 Hz `PoseStream`
/// updates so 800 Hz execution stays C1-smooth and never trips the 5,000 deg/s² crank guard.
#[derive(Debug, Clone, Copy)]
pub struct PoseFilter {
    pub x: [f64; LEGS],
    pub v: [f64; LEGS],
}

const STREAM_OMEGA: f64 = 135.0; // rad/s (~21 Hz bandwidth)
const STREAM_A_MAX: [f64; LEGS] = [4500.0, 4500.0, 4500.0, 900.0, 900.0, 900.0]; // mm/s² and deg/s²

/// The span the board measures a tag's accel over: the mean of the last two accepted spans (fw_admit.c). With no
/// earlier span, the span itself.
fn board_span(dt: f64, dt_prev: f64) -> f64 {
    if dt_prev > 0.0 {
        0.5 * (dt + dt_prev)
    } else {
        dt
    }
}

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

    /// One tick of the stream. `dt` is the link time since the last tag the board accepted, `dt_prev` the span before
    /// it (0: none), `nominal` the plant's step. The board reads a tag's accel as `dv / ((dt + dt_prev) / 2)`
    /// (fw_admit.c): the velocity moves over that span and the position over `dt`, so the accel the board reads is the
    /// accel commanded here, whatever the spacing of the tags. A repeated tag (`dt` 0) moves nothing.
    pub fn step(
        &mut self,
        target: &[f64; LEGS],
        dt: f64,
        dt_prev: f64,
        nominal: f64,
    ) -> [f64; LEGS] {
        if !dt.is_finite() || dt <= 0.0 {
            return self.x;
        }
        let dt_avg = board_span(dt, dt_prev);
        // The derivative is taken over at least half a nominal step, so a span that is nearly zero cannot spike the
        // commanded accel. The velocity still moves over `dt_avg`, so a short span moves it little.
        let dt_d = dt_avg.max(0.5 * nominal);
        let mut acc = [0.0; LEGS];
        for i in 0..LEGS {
            if !target[i].is_finite() {
                continue;
            }
            let a_max = STREAM_A_MAX[i];
            // The error the cap bounds: the target less the position the filter holds now.
            let e_now = target[i] - self.x[i];
            // The pd and the envelope take the error widened by the motion a short span misses: it moves the filter over less
            // than one nominal step, v × (nominal − dt). Zero at the nominal spacing, where the error is measured at `x` as it
            // always was, and continuous at it, so irregular spacing does not switch the term on and off. Without it, the
            // regular span after a near-zero pair reads the pair's missing motion as an error, and the pd spikes by
            // w² × velocity × nominal (#1397). Over a gap the error stays at `x`; the cap below bounds the move.
            let e = e_now + self.v[i] * (nominal - dt).max(0.0);
            let v = self.v[i];
            // Stopping-velocity envelope for semi-implicit Euler over one span (exact for equal spans): stops at the
            // target within a_max with zero overshoot and zero chattering.
            let adt = a_max * dt_avg;
            let v_cap = 0.5 * (-adt + (adt * adt + 8.0 * a_max * e.abs()).sqrt());
            let v_env = e.signum() * v_cap;
            let a_pd =
                (STREAM_OMEGA * STREAM_OMEGA * e - 2.0 * STREAM_OMEGA * v).clamp(-a_max, a_max);
            let v_pd = v + a_pd * dt_avg;
            let v_target = if e >= 0.0 {
                v_pd.min(v_env)
            } else {
                v_pd.max(v_env)
            };
            // The position moves over `dt`, so no tick may carry the stream past its target: the velocity is also capped at
            // the error over that span, measured at `x` (the position the move starts from). It binds across a gap, which the
            // envelope (over `dt_avg`) would otherwise coast through. At the nominal spacing it binds only on a final approach,
            // where the velocity would carry the filter past the target within one tick; the pre-change step, which has no cap,
            // can overshoot there.
            let v_target = if e_now >= 0.0 {
                v_target.min(e_now / dt)
            } else {
                v_target.max(e_now / dt)
            };
            acc[i] = ((v_target - v) / dt_d).clamp(-a_max, a_max);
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
            self.v[i] += acc[i] * scale * dt_avg;
            self.x[i] += self.v[i] * dt;
        }
        self.x
    }

    /// Smoothly decelerate velocity to zero within `STREAM_A_MAX`, over the same spans as `step`; returns
    /// `(pose, stopped)`.
    pub fn brake(&mut self, dt: f64, dt_prev: f64) -> ([f64; LEGS], bool) {
        if !dt.is_finite() || dt <= 0.0 {
            return (self.x, !self.is_moving());
        }
        let dt_avg = board_span(dt, dt_prev);
        let mut moving = false;
        for i in 0..LEGS {
            let dv = STREAM_A_MAX[i] * dt_avg;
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

    /// The derivative is taken over at least half a nominal step (the floor), so a span of 1e-6 s moves the velocity by
    /// `a_max × span` and reads `a_max × 2 × span / nominal`. Without the floor the same velocity change over the span
    /// itself reads the full `a_max`.
    #[test]
    fn a_span_under_half_nominal_reads_its_share_of_the_limit() {
        let nominal = 1.0 / 800.0;
        let span = 1e-6;
        let mut f = PoseFilter::new();
        f.step(&[1.0, 0.0, 0.0, 0.0, 0.0, 0.0], span, span, nominal);
        let reading = f.v[0] / span;
        let bound = STREAM_A_MAX[0] * 2.0 * span / nominal;
        assert!(
            reading <= bound * (1.0 + 1e-9),
            "a {span} s span reads {reading} on the first axis, above its floored share {bound}"
        );
    }

    /// The filter before the measured-span change: one nominal span per tick, the error measured where the filter stands.
    fn nominal_reference_step(
        x: &mut [f64; LEGS],
        v: &mut [f64; LEGS],
        target: &[f64; LEGS],
        dt: f64,
    ) {
        let mut acc = [0.0; LEGS];
        for i in 0..LEGS {
            let a_max = STREAM_A_MAX[i];
            let e = target[i] - x[i];
            let adt = a_max * dt;
            let v_cap = 0.5 * (-adt + (adt * adt + 8.0 * a_max * e.abs()).sqrt());
            let v_env = e.signum() * v_cap;
            let a_pd =
                (STREAM_OMEGA * STREAM_OMEGA * e - 2.0 * STREAM_OMEGA * v[i]).clamp(-a_max, a_max);
            let v_pd = v[i] + a_pd * dt;
            let v_target = if e >= 0.0 {
                v_pd.min(v_env)
            } else {
                v_pd.max(v_env)
            };
            acc[i] = ((v_target - v[i]) / dt).clamp(-a_max, a_max);
        }
        for i in 0..LEGS {
            v[i] += acc[i] * dt;
            x[i] += v[i] * dt;
        }
    }

    /// On a 100 mm/s ramp and a 10 mm step at the nominal spacing the filter is the one that stepped the nominal period, tick
    /// for tick. Neither trajectory reaches the final approach where the velocity cap binds and the output differs (#1397).
    #[test]
    fn at_the_nominal_spacing_a_ramp_and_a_step_track_the_nominal_filter() {
        let nominal = 1.0 / 800.0;
        let mut f = PoseFilter::new();
        let (mut x, mut v) = ([0.0; LEGS], [0.0; LEGS]);
        for k in 1..=1600 {
            let t = k as f64 * nominal;
            let z = if k < 800 { 100.0 * t } else { 10.0 };
            let target = [0.0, 0.0, z, 0.0, 0.0, 0.0];
            let got = f.step(&target, nominal, nominal, nominal);
            nominal_reference_step(&mut x, &mut v, &target, nominal);
            for i in 0..LEGS {
                assert!(
                    (got[i] - x[i]).abs() <= 1e-9,
                    "tick {k}, leg {i}: the filter reads {} where the nominal filter reads {}",
                    got[i],
                    x[i]
                );
            }
        }
    }
}
