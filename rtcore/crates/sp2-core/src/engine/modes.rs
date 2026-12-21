//! Control modes and pre-allocated trajectory player for the 800 Hz tick loop.

use crate::LEGS;
use crate::kin::CrankIK;
use crate::tag_grid::{FILTER_DT_MAX_S, PD_SUBSTEP_S, a_cap, a_cap_at};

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
    /// Set calibrated zero-error trim target (rad per crank); `None` clears trim.
    SetCalZero(Option<[f64; LEGS]>),
}

/// Critically damped, acceleration-limited 2nd-order pose tracker for 120 Hz `PoseStream`
/// updates so 800 Hz execution stays C1-smooth and never trips the 5,000 deg/s² crank guard.
///
/// The invariant that keeps it inside the space the wall gate certified: a stop planned on any tick can be carried out on every later tick.
/// Each axis owes a deceleration `need` (the least constant one that stops it at its target); the crank-acceleration budget must cover
/// `sum(gain * need)` on every tick, so an axis that is braking keeps the deceleration it planned with, and an axis that starts, or speeds up,
/// takes only what is left (`allowances`). The budget does not fall mid-stop: it is planned at the largest spacing ratio the tick stream can
/// show (`rho_max`, 1 for a steady stream), the board's reading of a spacing that grew being `tag_grid::a_cap_at`.
#[derive(Debug, Clone, Copy)]
pub struct PoseFilter {
    pub x: [f64; LEGS],
    pub v: [f64; LEGS],
    /// The target of the last `step` (NaN: none): what `brake` stops short of.
    pub(super) tgt: [f64; LEGS],
    /// The spacings the tick stream declares it keeps within, `(least, greatest)` seconds (`with_spacing_window`); `None`: a steady stream, every
    /// tick the spacing of the last. The stop is planned for the least (`need`) and the budget for their ratio (`a_cap_at`).
    pub(super) window: Option<(f64, f64)>,
    /// How many steps (and brakes) were taken at a spacing outside the declared window: the bound `need` proves holds for the window only, so a
    /// nonzero count is a stream that broke what it declared. Such a step is planned at its own, shorter spacing (never more credit than it has).
    spacing_violations: u64,
    shortfalls: u64,
    /// The spacing of the last step the board was sent (0: none yet). The board reads a step at `a * 2 rho / (1 + rho)`, `rho` this step's spacing
    /// over this one (`tag_grid`), so a step is also held under `a_cap(dt, dt_prev)`: the safety net for a spacing outside the declared ratio. It
    /// belongs to the tag stream, not to the filter's state: `reset` moves the pose and keeps it, and the engine tells it the spacing of the ticks the
    /// filter did not step (`note_spacing`).
    pub(super) dt_prev: f64,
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
}

/// One step of `PoseFilter` as `propose` plans it: the target of each axis after this step (`tgt`), the span `dt` it is taken over (clamped to
/// `FILTER_DT_MAX_S`) and the acceleration each axis would take (`acc`).
#[derive(Debug, Clone, Copy)]
pub(super) struct Proposal {
    pub tgt: [f64; LEGS],
    pub dt: f64,
    pub acc: [f64; LEGS],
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
            dt_prev: 0.0,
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
        }
    }

    /// A filter whose stops are planned for a stream whose every spacing lies in `[least, greatest]` seconds (`greatest` at most
    /// `FILTER_DT_MAX_S`): the declaration the bound of `need` is proved for. The owner of the stream says it and the filter counts the steps
    /// that break it (`spacing_violations`). A window that is not finite and ordered is a steady stream.
    pub fn with_spacing_window(least: f64, greatest: f64) -> Self {
        let mut f = Self::new();
        if least.is_finite() && greatest.is_finite() && least > 0.0 && greatest >= least {
            f.window = Some((least, greatest.min(FILTER_DT_MAX_S)));
        }
        f
    }

    /// The steps taken at a spacing outside the declared window since this filter was made (always 0 for a steady stream).
    pub fn spacing_violations(&self) -> u64 {
        self.spacing_violations
    }

    /// The number of (tick, axis) pairs where the allowance was below what the axis's planned stop owes: zero whenever the targets and the
    /// spacings stay as declared (a stop planned on one tick is payable on every later one), and the only thing that makes it grow is a
    /// target that jumped or a budget that fell; a stop that no deceleration up to `STREAM_A_MAX` makes (`stop`, #1514) counts too, though
    /// the budget pays what `need` asks of it. A stop planned on the whole allowance and paid less goes past its target (#1495).
    pub fn shortfalls(&self) -> u64 {
        self.shortfalls
    }

    /// The largest ratio of spacing declared (1 for a steady stream): the budget a stop is planned under is `a_cap_at` it.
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

    /// A tick the filter did not step (a Hold, a trajectory) was sent at spacing `dt`: the next step's ratio is to it.
    pub fn note_spacing(&mut self, dt: f64) {
        if dt.is_finite() && dt > 0.0 {
            self.count_spacing(dt);
            self.dt_prev = dt.min(FILTER_DT_MAX_S);
        }
    }

    pub fn reset(&mut self, pose: [f64; LEGS]) {
        self.x = pose;
        self.v = [0.0; LEGS];
        self.tgt = [f64::NAN; LEGS];
        self.hist = None;
        self.plan_tgt = None;
    }

    pub fn is_moving(&self) -> bool {
        self.v.iter().any(|&v| v.abs() > 1e-3)
    }

    pub fn step(&mut self, target: &[f64; LEGS], dt: f64) -> [f64; LEGS] {
        let Some(p) = self.propose(target, dt) else {
            return self.x;
        };
        self.advance(&p, &p.acc)
    }

    /// What a step would do at the budget the fixed gains and the window give: the targets and allowances, and the acceleration of each axis.
    /// (Counts the spacing, the shortfalls and drops the dust of an axis at rest, as the step itself does.) `None`: the step is not taken.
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
        let lim = self.allowances(&tgt, &active, dt, dt_min);
        let lim = self.coordinated(&tgt, &active, &lim, dt_min);
        let mut acc = [0.0; LEGS];
        for i in 0..LEGS {
            if !target[i].is_finite() {
                continue;
            }
            if !active[i] {
                // at its target and still (within `ACTIVE_EPS`): the dust of speed it has is dropped, not steered: it is allowed no acceleration
                self.v[i] = 0.0;
                continue;
            }
            let a_max = lim[i];
            let e = target[i] - self.x[i];
            let v = self.v[i];
            // The fastest speed after this step from which a stop at `a_max` is still feasible for every admissible spacing to come
            // (`need` has B): B(v', a) <= e - v' dt, solved for v'.
            let g = dt - 0.5 * dt_min;
            let d = (e.abs() - a_max * dt_min * dt_min / 8.0).max(0.0);
            let v_cap = -a_max * g + (a_max * a_max * g * g + 2.0 * a_max * d).sqrt();
            let v_env = e.signum() * v_cap;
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
            acc[i] = ((v_target - v) / dt).clamp(-a_max, a_max);
        }
        Some(Proposal { tgt, dt, acc })
    }

    /// The allowances of a step, each axis's cut to the share that keeps the axes arriving together (phase synchronization, #1521). Each axis on its
    /// own, a step to a far pose takes the axes to their targets at different times, and the path in pose space is not the straight segment: the
    /// stream left the certified space on 56 of 312 certified rays with every target certified. An axis whose allowance is the limit to its
    /// own time to go, `lim / |e|`, takes the least of those over the axes, `ratio`, so axis `i` is held to `|e_i| ratio`: remaining distances, speeds
    /// and accelerations stay in the proportion of the distances (the clamped axes of a critically damped tracker are linear in `e`), and the pose
    /// moves along the segment to its target. Never below the deceleration the axis owes (`need`) and never above what the budget allowed, so a
    /// stop planned stays paid and the fixed-gain estimate of the crank acceleration stays within its budget; the board's own reading, which a cut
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

    /// Takes the step `p` with the accelerations `acc` (velocity first, then position).
    pub(super) fn advance(&mut self, p: &Proposal, acc: &[f64; LEGS]) -> [f64; LEGS] {
        for i in 0..LEGS {
            self.v[i] += acc[i] * p.dt;
            self.x[i] += self.v[i] * p.dt;
        }
        self.tgt = p.tgt;
        self.dt_prev = p.dt;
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
        let mut lim = self.allowances(&tgt, &active, dt, dt_min);
        if sigma < 1.0 {
            for i in 0..LEGS {
                let need = self.need(i, tgt[i], dt_min).min(lim[i]);
                lim[i] = need + sigma * (lim[i] - need);
            }
        }
        let lim = self.coordinated_brake(&tgt, &active, &lim, dt_min);
        let mut moving = false;
        for i in 0..LEGS {
            let shed = (lim[i] * dt).min(self.v[i].abs());
            let v = self.v[i] - self.v[i].signum() * shed;
            if v.abs() <= STOPPED_V {
                self.v[i] = 0.0;
            } else {
                self.v[i] = v;
                moving = true;
            }
            self.x[i] += self.v[i] * dt;
        }
        self.dt_prev = dt;
        (self.x, !moving)
    }

    /// The least constant deceleration (mm/s^2, deg/s^2) with which axis `i`, at its pose and speed, is feasibly stopped at `target`,
    /// for steps no shorter than `dt_min`: what the stop planned on an earlier tick owes this tick. Unknown, behind it, or beyond
    /// `STREAM_A_MAX`: the whole of it, or the one step's stop `v / dt_min` where that is less.
    ///
    /// The bound of a stop. A stop at deceleration `a` is a run of steps `h_k` (velocity first, then position, as `step` and `brake` take it); every
    /// step but the last sheds `a h_k`, and the last, shorter than a full one, sheds the `w < a h_N` that is left and moves nothing. The distance is
    /// `(v^2 - w^2) / (2a) - (a / 2) * sum h_k^2` over the full steps, and they shed `sum h_k = (v - w) / a`. With every `h_k >= dt_min` the sum of
    /// squares is at least `dt_min (v - w) / a`, so the distance is at most `f(w) = (v^2 - w^2) / (2a) - dt_min (v - w) / 2`, greatest at
    /// `w = a dt_min / 2` (below `v`, as `need` keeps `a <= v / dt_min`): the supremum, reached by a run of steps all `dt_min` and a last one that leaves
    /// that `w`, is
    ///     B(v, a) = (v - a dt_min / 2)^2 / (2a) = v^2 / (2a) - v dt_min / 2 + a dt_min^2 / 8
    /// whatever the steps in between are, long or short, in any order; no longest spacing enters. (Not a margin to spare: `B` is exact, so the
    /// stop of a planned tick owes the next tick exactly the deceleration it was planned at, `need = lim`, and `allowances` must pay it whole.) A step `h >= dt_min` taken at deceleration `a` from a state with
    /// `B(v, a) <= e` leaves one with `B(v', a) <= e'`, for `B(v) - B(v') = h (v + v') / 2 - a h dt_min / 2` and `e - e' = v' h`, so
    /// `(B(v) - B(v')) - (e - e') = (v - v') (h - dt_min) / 2 >= 0`: a stop planned on one tick is feasible on every later tick, for every
    /// sequence of spacings no shorter than `dt_min`. Its smaller root in `a` is returned.
    fn need(&self, i: usize, target: f64, dt_min: f64) -> f64 {
        self.stop(i, target, dt_min).0
    }

    /// `need`, and whether that stop is feasible at all: `false` where no deceleration up to `STREAM_A_MAX` ends the axis at its target (it is at
    /// or past the target at a speed one step cannot shed, or the target is nearer than `B(v, STREAM_A_MAX)`). `need` is capped, so on its own it
    /// hides such a stop: whenever the budget pays the cap, `lim == need` and the axis still goes past (#1514). `shortfalls` counts it.
    pub(super) fn stop(&self, i: usize, target: f64, dt_min: f64) -> (f64, bool) {
        let v = self.v[i].abs();
        if v <= ACTIVE_EPS || !target.is_finite() {
            return (0.0, true);
        }
        // Never more than one step's stop: at `v / dt_min` the speed is shed in any step no shorter than `dt_min`, moving nothing, so
        // a speed that is dust (an axis at its target, left a tick behind by another's stop) is owed dust, not the whole of `STREAM_A_MAX`.
        let one_step = v / dt_min;
        let a = STREAM_A_MAX[i].min(one_step);
        let e = (target - self.x[i]) * self.v[i].signum();
        // (a stop at `a` that is the one step's stop is feasible whatever `e` is; one capped at `STREAM_A_MAX` is, only if `B(v, a) <= e`)
        let capped = STREAM_A_MAX[i] < one_step;
        if e <= 0.0 {
            return (a, !capped);
        }
        let e0 = e + 0.5 * v * dt_min;
        let disc = e0 * e0 - 0.25 * dt_min * dt_min * v * v;
        if disc < 0.0 {
            return (a, !capped);
        }
        let root = v * v / (e0 + disc.sqrt());
        // (a stop planned on the whole of `STREAM_A_MAX` is at equality by design, `root == a` to rounding: `BUDGET_EQUALITY`, as in `allowed`)
        (root.min(a), !capped || root <= a * (1.0 + BUDGET_EQUALITY))
    }

    /// The crank acceleration (deg/s^2) a pose acceleration `acc` (mm/s^2 for the three linear axes, deg/s^2 for the three angular) is estimated to
    /// ask of any one crank: the fixed gains times `|acc|`, summed. An estimate of the first-order term at one pose; the board's own reading, which
    /// holds the gain where the pose is and the curvature too, is what `crank_check` verifies.
    pub(super) fn crank_accel_est(&self, acc: &[f64; LEGS]) -> f64 {
        (0..LEGS).map(|j| GAINS_FIXED[j] * acc[j].abs()).sum()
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
        let lim = self.allowed(tgt, &active, self.budget(dt, self.dt_prev), dt_min);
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

    /// The crank-acceleration budget of a step of spacing `dt` after one of `dt_prev` (deg/s^2).
    pub(super) fn budget(&self, dt: f64, dt_prev: f64) -> f64 {
        QDD_BUDGET
            .min(a_cap_at(self.rho_max()))
            .min(a_cap(dt, dt_prev))
    }

    /// The deceleration of each axis in the gentlest stop that still ends at the last target (`need`; for an axis with no target, the one step's stop).
    pub(super) fn planned_stop(&self, tgt: &[f64; LEGS], dt_min: f64) -> [f64; LEGS] {
        std::array::from_fn(|i| {
            if tgt[i].is_finite() {
                self.need(i, tgt[i], dt_min)
            } else {
                STREAM_A_MAX[i].min(self.v[i].abs() / dt_min)
            }
        })
    }

    /// Per-axis acceleration allowances (mm/s^2, deg/s^2) such that, with each axis allowed at least its `need`, the `active` axes together stay
    /// within the crank-acceleration budget: the rest of the budget is shared by the active axes in one proportion of what they could use above
    /// their need. An axis that starts or speeds up gets only that; one that is braking is never taken below what it owes.
    fn allowances(
        &mut self,
        tgt: &[f64; LEGS],
        active: &[bool; LEGS],
        dt: f64,
        dt_min: f64,
    ) -> [f64; LEGS] {
        let budget = self.budget(dt, self.dt_prev);
        let lim = self.allowed(tgt, active, budget, dt_min);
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

    fn allowed(
        &self,
        tgt: &[f64; LEGS],
        active: &[bool; LEGS],
        budget: f64,
        dt_min: f64,
    ) -> [f64; LEGS] {
        let mut need = [0.0; LEGS];
        let mut room = [0.0; LEGS];
        for i in 0..LEGS {
            if active[i] {
                need[i] = self.need(i, tgt[i], dt_min);
                room[i] = STREAM_A_MAX[i] - need[i];
            }
        }
        let owed = self.crank_accel_est(&need);
        if owed > budget * (1.0 + BUDGET_EQUALITY) {
            // not payable (a target that jumped, a budget that fell): all the budget goes to the stops, in proportion to what they owe
            return need.map(|n| n * (budget / owed));
        }
        if owed >= budget {
            // A stop planned at the whole budget owes the next tick the whole budget: `B` is exact (see `need`), so `owed == budget` is the
            // design, and rounding puts it on either side. Cutting the stop by the rounding (`budget / owed`, one part in 1e-12) leaves
            // the next tick a little more to stop, which cuts it more: the cut grew from 1e-12 to 7e-4 over one stop (#1495). Paid whole.
            return need;
        }
        let pool = self.crank_accel_est(&room);
        let s = if pool > budget - owed {
            (budget - owed) / pool
        } else {
            1.0
        };
        // (an axis that is not `active` is at its target and still: it is allowed nothing, so the budget the active axes share is the whole of it
        // that is spent; an allowance outside the sum is a deceleration the next tick owes that nothing paid for, #1495)
        let mut lim = [0.0; LEGS];
        for i in 0..LEGS {
            if active[i] {
                lim[i] = need[i] + s * (STREAM_A_MAX[i] - need[i]);
            }
        }
        lim
    }
}

/// The Jacobian gains the budget shares by (deg/mm for x, y, z, deg/deg for roll, pitch, yaw): those near home, not a bound over the motion space.
const GAINS_FIXED: [f64; LEGS] = [0.50, 0.50, 0.50, 2.60, 2.60, 2.60];

/// The combined crank-acceleration budget of a stream step (deg/s^2): 72% of the guard, the margin the filter's own estimate needs.
const QDD_BUDGET: f64 = 3600.0;

/// How far (relative) the crank acceleration the planned stops owe may stand above the budget and still be paid whole: rounding, not a change
/// in the budget (the stops' arithmetic has errors of 1e-15 per tick; 1e-9 is six orders above, and nothing real changes the budget by that
/// little: the guard stands 40% over it).
pub(super) const BUDGET_EQUALITY: f64 = 1e-9;

/// A braking axis at or under this speed (`PoseFilter::is_moving`'s threshold) has stopped: a brake held under `a_cap` sheds a fraction of the
/// speed a step and would otherwise approach zero for ever.
pub(super) const STOPPED_V: f64 = 1e-3;

/// An axis with a speed or a distance to its target above this (mm, deg, per second) counts as one the acceleration budget is shared among.
const ACTIVE_EPS: f64 = 1e-6;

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
