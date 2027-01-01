//! The pre-allocated trajectory player of the 800 Hz tick loop, and the spline its plans are staged as.

use std::ops::Range;

use crate::AXES;
use crate::machine::Kinematics;

/// Maximum pre-allocated trajectory samples (60 s @ 800 Hz = 48,000 samples, ~2.3 MB).
pub const MAX_TRAJ_SAMPLES: usize = 48_000;

/// Pre-allocated trajectory sample store (loaded outside the hot path, read zero-alloc).
#[derive(Debug, Clone)]
pub struct TrajectoryStore {
    samples: Vec<[f64; AXES]>,
    /// The second derivatives of the spline through `samples`, per sample interval squared (`spline_curvature`, solved off the real-time
    /// thread and handed to `load`; `eval` reads them).
    curv: Vec<[f64; AXES]>,
    len: usize,
    dt: f64,
    id: u64,
}

impl TrajectoryStore {
    pub fn with_capacity(cap: usize) -> Self {
        Self {
            samples: vec![[0.0; AXES]; cap],
            curv: vec![[0.0; AXES]; cap],
            len: 0,
            dt: 1.0 / 800.0,
            id: 0,
        }
    }

    /// Load a compiled trajectory into the pre-allocated buffer (returns `false` if invalid/too large). `curv` is `spline_curvature(poses)`,
    /// computed by the caller off the real-time thread: this call only copies, so a load costs the tick no more than a copy of the samples.
    pub fn load(&mut self, id: u64, dt: f64, poses: &[[f64; AXES]], curv: &[[f64; AXES]]) -> bool {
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
    pub fn eval(&self, elapsed_s: f64) -> ([f64; AXES], bool) {
        if self.len == 0 {
            return ([0.0; AXES], true);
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
        let mut out = [0.0; AXES];
        for k in 0..AXES {
            out[k] = v * p0[k] + u * p1[k] + cu * m1[k] + cv * m0[k];
        }
        (out, false)
    }

    /// How many ticks of the engine's grid (`rate_hz`, from the plan's start) the plan plays; 0 for an empty store, or a grid that is not positive
    /// and finite.
    pub fn ticks(&self, rate_hz: f64) -> u64 {
        if self.len == 0 || !(rate_hz > 0.0 && rate_hz.is_finite()) {
            return 0;
        }
        (((self.len - 1) as f64 * self.dt * rate_hz).floor() as u64).saturating_add(1)
    }

    /// The first of `ticks` (`Self::ticks`) at which `eval`'s pose is outside the crank model's reach: its time (s) and the stored sample nearest to
    /// it. The trajectory mode sends `eval`'s poses, so the samples alone do not decide what it plays.
    pub fn first_unreachable_tick(
        &self,
        ik: &Kinematics,
        rate_hz: f64,
        mut ticks: Range<u64>,
    ) -> Option<(f64, usize)> {
        ticks.find_map(|k| {
            let t = k as f64 / rate_hz;
            let (pose, _) = self.eval(t);
            (!ik.reachable(&pose)).then(|| {
                let nearest = ((t / self.dt).round() as usize).min(self.len - 1);
                (t, nearest)
            })
        })
    }
}

/// The not-a-knot cubic spline through the samples (the host's own plans are cubic splines: host/routines/model.py), as its second
/// derivatives. Not-a-knot makes the third derivative continuous across the second and the second-to-last sample, so any cubic is
/// reproduced exactly, ends included: a plan that ends in an acceleration is not given a velocity step there by the interpolation.
/// In sample units the interior rows are `M[i-1] + 4 M[i] + M[i+1] = 6 (p[i-1] - 2 p[i] + p[i+1])`; the end conditions
/// `M[0] = 2 M[1] - M[2]` and `M[n-1] = 2 M[n-2] - M[n-3]` make `M[1]` and `M[n-2]` alone in their rows, and the rest is a tridiagonal solve
/// (about 1e6 flops for a 15,001-sample plan: it allocates and runs where the plan is staged, never on the real-time tick).
pub fn spline_curvature(p: &[[f64; AXES]]) -> Vec<[f64; AXES]> {
    let n = p.len();
    let mut m = vec![[0.0; AXES]; n];
    if n < 3 {
        return m;
    }
    let d = |i: usize, k: usize| 6.0 * (p[i - 1][k] - 2.0 * p[i][k] + p[i + 1][k]);
    if n == 3 {
        for k in 0..AXES {
            let second = d(1, k) / 6.0;
            for row in &mut m {
                row[k] = second;
            }
        }
        return m;
    }
    let mut fac = vec![0.0; n];
    for k in 0..AXES {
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

#[cfg(all(test, machine = "stewart"))]
mod tests;
