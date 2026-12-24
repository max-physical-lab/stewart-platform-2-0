//! Control modes and pre-allocated trajectory player for the 800 Hz tick loop.

use crate::LEGS;
use crate::kin::CrankIK;
use crate::tag_grid::{A_G, FILTER_DT_MAX_S, PD_SUBSTEP_S, V_G, a_cap_at};

/// Maximum pre-allocated trajectory samples (60 s @ 800 Hz = 48,000 samples, ~2.3 MB).
pub const MAX_TRAJ_SAMPLES: usize = 48_000;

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
        pose: [f64; LEGS],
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
    /// Braking a trajectory in crank space (`tick.rs`): a trajectory has no pose-filter velocity to brake
    /// with, so a Hold that froze its setpoint dropped the commanded crank speed to zero in one tick and the
    /// accel guard read v/dt on the stop itself (#1684). From `q0` at `t0` along `v0` (rad/s), decelerating
    /// linearly to rest over `dur`, then `CrankHold` at the final cranks.
    CrankBrake {
        q0: [f64; LEGS],
        v0: [f64; LEGS],
        t0: f64,
        dur: f64,
    },
    /// A finished crank brake: holds the brake's final cranks exactly, in crank space. Ending the brake
    /// into `Hold{FK(q)}` would re-solve IK on the next tick and step by the FK->IK round-trip residual,
    /// so the end state is this mode instead — counted as a Hold everywhere a Hold is required, and new
    /// motion is accepted from it (unlike the still-running `CrankBrake`).
    CrankHold {
        q: [f64; LEGS],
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

    /// The first tick, on the engine's tick grid (`rate_hz`, from the plan's start), at which `eval`'s pose is outside the crank model's
    /// reach: its time (s) and the stored sample nearest to it. The trajectory mode sends `eval`'s poses, so the samples alone do not
    /// decide what it plays. `None` for an empty store, or a grid that is not positive and finite.
    pub fn first_unreachable_tick(&self, ik: &CrankIK, rate_hz: f64) -> Option<(f64, usize)> {
        if self.len == 0 || !(rate_hz > 0.0 && rate_hz.is_finite()) {
            return None;
        }
        let ticks = ((self.len - 1) as f64 * self.dt * rate_hz).floor() as u64;
        (0..=ticks).find_map(|k| {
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

/// Critically damped, acceleration-limited 2nd-order pose tracker for 120 Hz `PoseStream`
/// updates so 800 Hz execution stays C1-smooth and never trips the 5,000 deg/s² crank guard.
///
/// The invariant that keeps it inside the space the wall gate certified: a stop planned on any tick can be carried out on every later tick.
/// Each axis owes a deceleration `need` (the least constant one that stops it at its target); the crank-acceleration budget (`budget`) must cover
/// `sum(gain * need)` on every tick, so an axis that is braking keeps the deceleration it planned with, and an axis that starts, or speeds up,
/// takes only what is left (`allowances`). It holds at any tick spacing, for the pose of a tick is where the axis stands at that tick's own time
/// on a path of that acceleration: a stop owes the same on a late tick as on a regular one, and the board, whose reading is a mean of the
/// acceleration between its frames, never reads more than was planned (`tag_grid`).
#[derive(Debug, Clone, Copy)]
pub struct PoseFilter {
    pub x: [f64; LEGS],
    pub v: [f64; LEGS],
    /// The target of the last `step` (NaN: none): what `brake` stops short of.
    pub(super) tgt: [f64; LEGS],
    /// The spacings the tick stream declares it keeps within, `(least, greatest)` seconds (`with_spacing_window`); `None`: a steady stream, every
    /// tick the spacing of the last. An axis that must stop within one step sheds what the least of them could ask (`need`), and where the gains are only
    /// an estimate the budget is what their ratio leaves of it (`tag_grid::a_cap_at`).
    pub(super) window: Option<(f64, f64)>,
    /// How many steps (and brakes) were taken at a spacing outside the declared window: a nonzero count is a stream that broke what it declared.
    pub(super) spacing_violations: u64,
    pub(super) shortfalls: u64,
    /// The crank angles of the last step (what `crank_check` reads the board's second difference against); `None` until the first `step_with`.
    pub(super) hist: Option<super::crank_check::Hist>,
    /// The steps `step_with` took although even the full brake of that step failed the check: the guarantee did not hold there (zero in any test).
    pub(super) crank_shortfalls: u64,
    /// The steps `step_with` took with less acceleration than it planned, for the check.
    pub(super) crank_limited: u64,
    /// The target the stop plan that holds from here was made for (`crank_check`): the plan is the filter's own braking steps toward it, ending at
    /// rest. `None`: no verified plan (the filter has not been checked, or took a shortfall); at rest a plan holds whatever this is.
    pub(super) plan_tgt: Option<[f64; LEGS]>,
    /// The spacing (s, clamped to `FILTER_DT_MAX_S`) that plan was verified at: its next step is the verified one only at that spacing.
    pub(super) plan_dt: f64,
    /// The ticks a verification was refused for the work budget, and the steps taken on a plan not verified at their own spacing (`crank_check`).
    pub(super) crank_budget_out: u64,
    pub(super) crank_unverified: u64,
    /// The most solves one tick spent on verifying.
    pub(super) crank_work_max: u64,
    /// The steps `step_with` and `brake_with` took on that plan's next step, for no other step passed the check.
    pub(super) crank_tail: u64,
    /// The tracker's bandwidth (rad/s): `STREAM_OMEGA`, the only bandwidth the daemon's stream runs at.
    omega: f64,
    /// For the stream it follows (`follow_with`): the most any one crank turns per unit of each axis (deg per mm, deg per deg), the most each axis is
    /// accelerated (mm/s^2, deg/s^2), and what its cranks are held to: the acceleration its stops are planned within (deg/s^2), and the speed (deg/s).
    gains: [f64; LEGS],
    a_max: [f64; LEGS],
    pub(super) budget: f64,
    pub(super) speed: f64,
}

/// Where each axis stands and how fast it goes.
#[derive(Debug, Clone, Copy)]
pub(super) struct Motion {
    pub x: [f64; LEGS],
    pub v: [f64; LEGS],
}

/// One step of `PoseFilter` as `propose` plans it: the target of each axis after this step (`tgt`), the span `dt` it is taken over (clamped to
/// `FILTER_DT_MAX_S`) and the motion it ends in (`to`).
#[derive(Debug, Clone, Copy)]
pub(super) struct Proposal {
    pub tgt: [f64; LEGS],
    pub dt: f64,
    pub to: Motion,
}

/// How far an axis at speed `v` goes in `dt` of shedding at `a`, and how fast it still goes then: it rests from where it stops.
pub(super) fn shed(v: f64, a: f64, dt: f64) -> (f64, f64) {
    if v == 0.0 {
        return (0.0, 0.0);
    }
    if v.abs() <= a * dt {
        return (0.5 * v * v.abs() / a, 0.0);
    }
    let after = v - v.signum() * a * dt;
    (0.5 * (v + after) * dt, after)
}

const STREAM_OMEGA: f64 = 135.0; // rad/s (~21 Hz bandwidth)
const STREAM_A_MAX: [f64; LEGS] = [4500.0, 4500.0, 4500.0, 900.0, 900.0, 900.0]; // mm/s² and deg/s²

impl Default for PoseFilter {
    fn default() -> Self {
        Self::new()
    }
}

impl PoseFilter {
    /// A filter for a steady tick stream: every tick is the spacing of the one before (a window of one spacing, whatever it is).
    pub fn new() -> Self {
        Self {
            x: [0.0; LEGS],
            v: [0.0; LEGS],
            tgt: [f64::NAN; LEGS],
            window: None,
            spacing_violations: 0,
            shortfalls: 0,
            hist: None,
            crank_shortfalls: 0,
            crank_limited: 0,
            plan_tgt: None,
            plan_dt: 0.0,
            crank_budget_out: 0,
            crank_unverified: 0,
            crank_work_max: 0,
            crank_tail: 0,
            omega: STREAM_OMEGA,
            gains: GAINS_FIXED,
            a_max: STREAM_A_MAX,
            budget: a_cap_at(1.0),
            speed: f64::INFINITY,
        }
    }

    /// A filter for a stream whose every spacing lies in `[least, greatest]` seconds (`greatest` at most `FILTER_DT_MAX_S`). The owner of the
    /// stream declares it and the filter counts the steps that break it (`spacing_violations`). A window that is not finite and ordered is a
    /// steady stream.
    pub fn with_spacing_window(least: f64, greatest: f64) -> Self {
        let mut f = Self::new();
        if least.is_finite() && greatest.is_finite() && least > 0.0 && greatest >= least {
            f.window = Some((least, greatest.min(FILTER_DT_MAX_S)));
            f.follow_with(None);
        }
        f
    }

    /// The largest ratio of spacing declared (1 for a steady stream), for `tag_grid::a_cap_at`.
    pub(super) fn rho_max(&self) -> f64 {
        self.window.map_or(1.0, |(lo, hi)| (hi / lo).max(1.0))
    }

    /// Counts `dt` if it lies outside the declared window (a steady stream declares none).
    fn count_spacing(&mut self, dt: f64) {
        if let Some((lo, hi)) = self.window
            && (dt < lo * (1.0 - 1e-9) || dt > hi * (1.0 + 1e-9))
        {
            self.spacing_violations += 1;
        }
    }

    /// The spacing a stop is planned for on a step of `dt`: the least of the window (or `dt`, if that is shorter: such a step is counted, by `count_spacing`, on the spacing as it came: before `step` clamps it).
    pub(super) fn dt_min(&self, dt: f64) -> f64 {
        match self.window {
            None => dt,
            Some((lo, _)) => lo.min(dt),
        }
    }

    /// A tick the filter did not step (a Hold, a trajectory) was sent at spacing `dt`.
    pub fn note_spacing(&mut self, dt: f64) {
        if dt.is_finite() && dt > 0.0 {
            self.count_spacing(dt);
        }
    }

    pub fn reset(&mut self, pose: [f64; LEGS]) {
        self.x = pose;
        self.v = [0.0; LEGS];
        self.tgt = [f64::NAN; LEGS];
        self.hist = None;
        self.plan_tgt = None;
    }

    /// The crank gains of the stream that starts. Those of the cone it is certified in are the most a crank turns there: its stops take the whole of
    /// `A_G`, and so does an axis that moves alone. `None`: the gains near home are only an estimate of those on its way, so a stop verified at one
    /// spacing can read higher at another, and is planned within what `a_cap_at` leaves for the widest change of spacing declared.
    pub(super) fn follow_with(&mut self, gains: Option<[f64; LEGS]>) {
        (self.gains, self.a_max, self.budget, self.speed) = match gains {
            Some(g) => (g, g.map(|per_unit| A_G / per_unit), A_G, V_G),
            None => (
                GAINS_FIXED,
                STREAM_A_MAX,
                a_cap_at(self.rho_max()),
                f64::INFINITY,
            ),
        };
    }

    pub fn is_moving(&self) -> bool {
        self.v.iter().any(|&v| v.abs() > 1e-3)
    }

    pub fn step(&mut self, target: &[f64; LEGS], dt: f64) -> [f64; LEGS] {
        let Some(p) = self.propose(target, dt) else {
            return self.x;
        };
        self.advance(&p, &p.to)
    }

    /// What a step would do under the budget the gains share: the targets, and the motion of each axis at the end of it. (Counts the spacing and
    /// the shortfalls, as the step itself does.) `None`: the step is not taken.
    pub(super) fn propose(&mut self, target: &[f64; LEGS], dt: f64) -> Option<Proposal> {
        if !dt.is_finite() || dt <= 0.0 {
            return None;
        }
        self.count_spacing(dt);
        let dt = dt.min(FILTER_DT_MAX_S);
        let mut tgt = self.tgt;
        let mut active = [false; LEGS];
        for i in 0..LEGS {
            if target[i].is_finite() {
                tgt[i] = target[i];
                active[i] =
                    self.v[i].abs() > ACTIVE_EPS || (target[i] - self.x[i]).abs() > ACTIVE_EPS;
            }
        }
        let dt_min = self.dt_min(dt);
        let lim = self.allowances(&tgt, &active, dt_min);
        let lim = self.coordinated(&tgt, &active, &lim, dt_min);
        let mut to = Motion {
            x: self.x,
            v: self.v,
        };
        for i in 0..LEGS {
            if !target[i].is_finite() {
                to.x[i] += self.v[i] * dt;
                continue;
            }
            if !active[i] {
                // at its target and still (within `ACTIVE_EPS`): the dust of speed it has is dropped, not steered: it is allowed no acceleration
                to.v[i] = 0.0;
                continue;
            }
            let a_max = lim[i];
            let e = target[i] - self.x[i];
            let v = self.v[i];
            let ahead = e * v.signum();
            if ahead > -AT_TARGET && 2.0 * ahead < v.abs() * dt {
                // it meets its target before a stop at the end of this step: it stops there, inside it
                let (by, after) = shed(v, self.need(i, target[i], dt_min).min(a_max), dt);
                (to.x[i], to.v[i]) = (self.x[i] + by, after);
                continue;
            }
            // The fastest speed `v'` after this step from which a stop at `a_max` still ends at the target: v'^2 / (2 a) <= |e| - (v + v') dt / 2.
            let half = 0.5 * a_max * dt;
            let left = 2.0 * e.abs() - e.signum() * v * dt;
            let v_env = e.signum() * ((half * half + a_max * left).sqrt() - half);
            // (a step longer than `PD_SUBSTEP_S` takes the PD in equal parts: the explicit PD is stable only for `omega dt` < 1)
            let parts = (dt / PD_SUBSTEP_S).ceil().max(1.0);
            let h = dt / parts;
            let (mut v_pd, mut left) = (v, e);
            for _ in 0..parts as usize {
                let a_pd =
                    (self.omega * self.omega * left - 2.0 * self.omega * v_pd).clamp(-a_max, a_max);
                v_pd += a_pd * h;
                left -= v_pd * h;
            }
            let v_target = if e >= 0.0 {
                v_pd.min(v_env)
            } else {
                v_pd.max(v_env)
            };
            to.v[i] = v + (v_target - v).clamp(-a_max * dt, a_max * dt);
            to.x[i] += 0.5 * (v + to.v[i]) * dt;
        }
        Some(Proposal { tgt, dt, to })
    }

    /// The allowances of a step, each axis's cut to the share that keeps the axes arriving together (phase synchronization, #1521). Each axis on its
    /// own, a step to a far pose takes the axes to their targets at different times, and the path in pose space is not the straight segment: the
    /// stream left the certified space on 56 of 312 certified rays with every target certified. An axis whose allowance is the limit to its
    /// own time to go, `lim / |e|`, takes the least of those over the axes, `ratio`, so axis `i` is held to `|e_i| ratio`: remaining distances, speeds
    /// and accelerations stay in the proportion of the distances (the clamped axes of a critically damped tracker are linear in `e`), and the pose
    /// moves along the segment to its target. Never below the deceleration the axis owes (`need`) and never above what the budget allowed, so a
    /// stop planned stays paid and the estimate of the crank acceleration stays within its budget; the board's own reading, which a cut
    /// of a different size on each axis can raise where terms that cancelled no longer do, is what `crank_check` verifies on every step.
    fn coordinated(
        &self,
        tgt: &[f64; LEGS],
        active: &[bool; LEGS],
        lim: &[f64; LEGS],
        dt_min: f64,
    ) -> [f64; LEGS] {
        let mut ratio = f64::INFINITY;
        for i in 0..LEGS {
            let e = (tgt[i] - self.x[i]).abs();
            if active[i] && e > ACTIVE_EPS {
                ratio = ratio.min(lim[i] / e);
            }
        }
        if !ratio.is_finite() {
            return *lim;
        }
        std::array::from_fn(|i| {
            if !active[i] {
                return lim[i];
            }
            let e = (tgt[i] - self.x[i]).abs();
            let need = self.need(i, tgt[i], dt_min).min(lim[i]);
            (e * ratio).max(need).min(lim[i])
        })
    }

    /// The allowances of a brake, each axis's cut to the share that stops the axes together (#1542). Each axis on its own, a brake sheds every
    /// axis at the deceleration its own stop owes or its allowance gives, the axes stop at different times, and the pose leaves the line it was
    /// moving along (13.6 mm from the certified segment on the stale-stream rays, past the 1.5 mm error ball, with every target certified). Axis
    /// `i`'s share is `|v_i| ratio`, `ratio` the least of `lim / |v|` over the moving axes: the slowest to stop sheds at its limit, the rest in the
    /// proportion of their speeds, so the speeds stay in proportion and the pose stops on the line it moves along. Never below what the axis owes
    /// (`need`: the stop at the target) and never above what the budget allowed, as in `coordinated`.
    fn coordinated_brake(
        &self,
        tgt: &[f64; LEGS],
        active: &[bool; LEGS],
        lim: &[f64; LEGS],
        dt_min: f64,
    ) -> [f64; LEGS] {
        let mut ratio = f64::INFINITY;
        for i in 0..LEGS {
            if active[i] {
                ratio = ratio.min(lim[i] / self.v[i].abs());
            }
        }
        // (an axis with no allowance at all, where the budget is owed whole: the others keep theirs, as without the cut)
        if !(ratio.is_finite() && ratio > 0.0) {
            return *lim;
        }
        std::array::from_fn(|i| {
            if !active[i] {
                return lim[i];
            }
            let need = self.need(i, tgt[i], dt_min).min(lim[i]);
            (self.v[i].abs() * ratio).max(need).min(lim[i])
        })
    }

    /// Takes the step `p`, to the motion `to`.
    pub(super) fn advance(&mut self, p: &Proposal, to: &Motion) -> [f64; LEGS] {
        (self.x, self.v) = (to.x, to.v);
        self.tgt = p.tgt;
        self.x
    }

    /// Smoothly decelerate velocity to zero, each axis at least at the deceleration its stop short of the last target was planned with, and the
    /// moving axes together at the budget; returns `(pose, stopped)`.
    pub fn brake(&mut self, dt: f64) -> ([f64; LEGS], bool) {
        self.brake_scaled(dt, 1.0)
    }

    /// `brake`, shedding at what the stop planned owes (`need`) and `sigma` of what the allowance gives above it: 1 is the brake, 0 the gentlest
    /// stop that still ends at the target (`crank_check`).
    pub(super) fn brake_scaled(&mut self, dt: f64, sigma: f64) -> ([f64; LEGS], bool) {
        if !dt.is_finite() || dt <= 0.0 {
            return (self.x, !self.is_moving());
        }
        self.count_spacing(dt);
        let dt = dt.min(FILTER_DT_MAX_S);
        let mut active = [false; LEGS];
        for i in 0..LEGS {
            active[i] = self.v[i].abs() > ACTIVE_EPS;
        }
        let dt_min = self.dt_min(dt);
        let tgt = self.tgt;
        let mut lim = self.allowances(&tgt, &active, dt_min);
        if sigma < 1.0 {
            for i in 0..LEGS {
                let need = self.need(i, tgt[i], dt_min).min(lim[i]);
                lim[i] = need + sigma * (lim[i] - need);
            }
        }
        let lim = self.coordinated_brake(&tgt, &active, &lim, dt_min);
        let mut moving = false;
        for i in 0..LEGS {
            let (by, v) = shed(self.v[i], lim[i], dt);
            self.x[i] += by;
            if v.abs() <= STOPPED_V {
                self.v[i] = 0.0;
            } else {
                self.v[i] = v;
                moving = true;
            }
        }
        (self.x, !moving)
    }

    /// The least constant deceleration (mm/s^2, deg/s^2) with which axis `i`, at its pose and speed, stops at `target`: `v^2 / (2 e)`, what the stop
    /// planned on an earlier tick owes this tick. The pose sent on a tick is where that stop stands at the tick's own time, so it owes the same
    /// whatever the spacings are. Unknown, behind it, or nearer than the axis can stop: the stop of one step, `v / dt_min`, up to the most the axis
    /// is accelerated.
    fn need(&self, i: usize, target: f64, dt_min: f64) -> f64 {
        self.stop(i, target, dt_min).0
    }

    /// `need`, and whether that stop is feasible at all: `false` where no deceleration up to `a_max` ends the axis at its target (it is at
    /// or past the target at a speed one step cannot shed, or nearer than its shortest stop). `need` is capped, so on its own it
    /// hides such a stop: whenever the budget pays the cap, `lim == need` and the axis still goes past (#1514). `shortfalls` counts it.
    pub(super) fn stop(&self, i: usize, target: f64, dt_min: f64) -> (f64, bool) {
        let v = self.v[i].abs();
        if v <= ACTIVE_EPS || !target.is_finite() {
            return (0.0, true);
        }
        let e = (target - self.x[i]) * self.v[i].signum() + AT_TARGET;
        let a = self.a_max[i];
        if v * v <= 2.0 * a * e {
            return (v * v / (2.0 * e), true);
        }
        // a speed that is dust (an axis at its target, left a tick behind by another's stop) is owed dust, not the whole of `a_max`
        let one_step = v / dt_min;
        (one_step.min(a), one_step <= a)
    }

    /// The crank acceleration (deg/s^2) a pose acceleration `acc` (mm/s^2 for the three linear axes, deg/s^2 for the three angular) is estimated to
    /// ask of any one crank: the gains times `|acc|`, summed. An estimate of the first-order term; the board's own reading, which holds the gain
    /// where the pose is and the curvature too, is what `crank_check` verifies.
    pub(super) fn crank_accel_est(&self, acc: &[f64; LEGS]) -> f64 {
        (0..LEGS).map(|j| self.gains[j] * acc[j].abs()).sum()
    }

    /// How long, at most, a speed across the segment to `tgt` goes on moving the pose off it (s): the time the filter takes to cover the distance to
    /// `tgt` under the allowances it is held to (`allowed`, as `propose` takes them), or `1 / omega`, the tracker's own time to shed a speed
    /// where the allowances do not bind (a critically damped tracker moves a speed `v` at most `v / (e omega)` off its line). While they bind, the
    /// tracker's demand `omega^2 e` is cut to the allowance of each axis together (`coordinated`), and no part of it goes to the speed across:
    /// it persists to the target (#1539, measured: ray 100, 60 ticks). `tube.rs` prices a turn by it. `dist` and `dir` are the distance to `tgt`
    /// and the unit direction of the segment in the scaled space of the ball metric (`scale`), `v_along` the speed along it.
    pub(super) fn traverse_time(
        &self,
        tgt: &[f64; LEGS],
        dt: f64,
        scale: &[f64; LEGS],
        dist: f64,
        dir: &[f64; LEGS],
        v_along: f64,
    ) -> f64 {
        let dt = dt.min(FILTER_DT_MAX_S);
        let dt_min = self.dt_min(dt);
        let mut active = [false; LEGS];
        for i in 0..LEGS {
            active[i] = self.v[i].abs() > ACTIVE_EPS || (tgt[i] - self.x[i]).abs() > ACTIVE_EPS;
        }
        let lim = self.allowed(tgt, &active, dt_min);
        // the acceleration along `dir` the allowances give: axis `i` takes `a |dir_i| / scale_i`
        let mut a = f64::INFINITY;
        for i in 0..LEGS {
            if active[i] && dir[i].abs() > 1e-12 {
                a = a.min(lim[i] * scale[i] / dir[i].abs());
            }
        }
        let own = 1.0 / self.omega;
        if !a.is_finite() || a <= 0.0 {
            return f64::INFINITY;
        }
        let v0 = v_along.max(0.0);
        let t = (-v0 + (v0 * v0 + 2.0 * a * dist).sqrt()) / a;
        t.max(own)
    }

    /// The deceleration of each axis in the gentlest stop that still ends at the last target (`need`; for an axis with no target, the one step's stop).
    pub(super) fn planned_stop(&self, tgt: &[f64; LEGS], dt_min: f64) -> [f64; LEGS] {
        std::array::from_fn(|i| {
            if tgt[i].is_finite() {
                self.need(i, tgt[i], dt_min)
            } else {
                self.a_max[i].min(self.v[i].abs() / dt_min)
            }
        })
    }

    /// Per-axis acceleration allowances (mm/s^2, deg/s^2) such that, with each axis allowed at least its `need`, the `active` axes together stay
    /// within the crank-acceleration budget: the rest of the budget is shared by the active axes in one proportion of what they could use above
    /// their need. An axis that starts or speeds up gets only that; one that is braking is never taken below what it owes.
    fn allowances(&mut self, tgt: &[f64; LEGS], active: &[bool; LEGS], dt_min: f64) -> [f64; LEGS] {
        let lim = self.allowed(tgt, active, dt_min);
        for i in 0..LEGS {
            if active[i] {
                let (need, feasible) = self.stop(i, tgt[i], dt_min);
                if lim[i] < need || !feasible {
                    self.shortfalls += 1;
                }
            }
        }
        lim
    }

    fn allowed(&self, tgt: &[f64; LEGS], active: &[bool; LEGS], dt_min: f64) -> [f64; LEGS] {
        let mut need = [0.0; LEGS];
        let mut room = [0.0; LEGS];
        for i in 0..LEGS {
            if active[i] {
                need[i] = self.need(i, tgt[i], dt_min);
                room[i] = self.a_max[i] - need[i];
            }
        }
        let owed = self.crank_accel_est(&need);
        if owed > self.budget * (1.0 + BUDGET_EQUALITY) {
            // not payable (a target that jumped): all the budget goes to the stops, in proportion to what they owe
            return need.map(|n| n * (self.budget / owed));
        }
        if owed >= self.budget {
            // A stop planned at the whole budget owes the next tick the whole budget (`need` is exact), so `owed == budget` is the design, and
            // rounding puts it on either side. Cutting the stop by the rounding (`budget / owed`, one part in 1e-12) leaves
            // the next tick a little more to stop, which cuts it more: the cut grew from 1e-12 to 7e-4 over one stop (#1495). Paid whole.
            return need;
        }
        let pool = self.crank_accel_est(&room);
        let s = if pool > self.budget - owed {
            (self.budget - owed) / pool
        } else {
            1.0
        };
        // (an axis that is not `active` is at its target and still: it is allowed nothing, so the budget the active axes share is the whole of it
        // that is spent; an allowance outside the sum is a deceleration the next tick owes that nothing paid for, #1495)
        let mut lim = [0.0; LEGS];
        for i in 0..LEGS {
            if active[i] {
                lim[i] = need[i] + s * (self.a_max[i] - need[i]);
            }
        }
        lim
    }
}

/// The gains a stream with no region is planned by (deg/mm for x, y, z, deg/deg for roll, pitch, yaw): those near home, not a bound over the motion
/// space.
const GAINS_FIXED: [f64; LEGS] = [0.50, 0.50, 0.50, 2.60, 2.60, 2.60];

/// How far (relative) the crank acceleration the planned stops owe may stand above the budget and still be paid whole: rounding, not a change
/// in the budget (the stops' arithmetic has errors of 1e-15 per tick; 1e-9 is six orders above, and nothing real changes the budget by that
/// little: the guard stands 14% over it).
pub(super) const BUDGET_EQUALITY: f64 = 1e-9;

/// A braking axis at or under this speed (`PoseFilter::is_moving`'s threshold) has stopped.
pub(super) const STOPPED_V: f64 = 1e-3;

/// How near its target (mm, deg) a stop ends that ends at it: above what the arithmetic of a pose rounds, under anything a crank follows.
const AT_TARGET: f64 = 1e-10;

/// An axis with a speed or a distance to its target above this (mm, deg, per second) counts as one the acceleration budget is shared among.
const ACTIVE_EPS: f64 = 1e-6;

#[cfg(test)]
mod tests;
