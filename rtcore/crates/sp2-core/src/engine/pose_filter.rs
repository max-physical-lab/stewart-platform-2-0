//! The pose filter: the followed or braked pose, per axis, within the crank-acceleration budget.

use crate::AXES;
use crate::tag_grid::{FILTER_DT_MAX_S, PD_SUBSTEP_S};

use super::limits::Limits;

/// Critically damped, acceleration-limited 2nd-order pose tracker for 120 Hz `PoseStream`
/// updates so 800 Hz execution stays C1-smooth and never trips the 5,000 deg/s² crank guard.
///
/// The invariant that keeps it inside the space the wall gate certified: a stop planned on any tick can be carried out on every later tick.
/// Each axis owes a deceleration `need` (the least constant one that stops it at its target); the crank-acceleration budget (`Limits::budget`) must cover
/// `sum(gain * need)` on every tick, so an axis that is braking keeps the deceleration it planned with, and an axis that starts, or speeds up,
/// takes only what is left (`allowances`). It holds at any tick spacing, for the pose of a tick is where the axis stands at that tick's own time
/// on a path of that acceleration: a stop owes the same on a late tick as on a regular one, and the board, whose reading is a mean of the
/// acceleration between its frames, never reads more than was planned (`tag_grid`).
#[derive(Debug, Clone, Copy)]
pub struct PoseFilter {
    pub x: [f64; AXES],
    pub v: [f64; AXES],
    /// The target of the last `step` (NaN: none): what `brake` stops short of.
    pub(crate) tgt: [f64; AXES],
    /// The spacings the tick stream declares it keeps within, `(least, greatest)` seconds (`with_spacing_window`); `None`: a steady stream, every
    /// tick the spacing of the last. An axis that must stop within one step sheds what the least of them could ask (`need`), and where the gains are only
    /// an estimate the budget is what their ratio leaves of it (`tag_grid::a_cap_at`).
    pub(crate) window: Option<(f64, f64)>,
    /// How many steps (and brakes) were taken at a spacing outside the declared window: a nonzero count is a stream that broke what it declared.
    pub(crate) spacing_violations: u64,
    pub(crate) shortfalls: u64,
    /// The crank angles of the last step (what `crank_check` reads the board's second difference against); `None` until the first `step_with`.
    pub(crate) hist: Option<super::crank_check::Hist>,
    /// The steps `step_with` took although even the full brake of that step failed the check: the guarantee did not hold there (zero in any test).
    pub(crate) crank_shortfalls: u64,
    /// The steps `step_with` took with less acceleration than it planned, for the check.
    pub(crate) crank_limited: u64,
    /// The target the stop plan that holds from here was made for (`crank_check`): the plan is the filter's own braking steps toward it, ending at
    /// rest. `None`: no verified plan (the filter has not been checked, or took a shortfall); at rest a plan holds whatever this is.
    pub(crate) plan_tgt: Option<[f64; AXES]>,
    /// The spacing (s, clamped to `FILTER_DT_MAX_S`) that plan was verified at: its next step is the verified one only at that spacing.
    pub(crate) plan_dt: f64,
    /// The ticks a verification was refused for the work budget, and the steps taken on a plan not verified at their own spacing (`crank_check`).
    pub(crate) crank_budget_out: u64,
    pub(crate) crank_unverified: u64,
    /// The most solves one tick spent on verifying.
    pub(crate) crank_work_max: u64,
    /// The steps `step_with` and `brake_with` took on that plan's next step, for no other step passed the check.
    pub(crate) crank_tail: u64,
    /// The tracker's bandwidth (rad/s): `STREAM_OMEGA`, the only bandwidth the daemon's stream runs at.
    omega: f64,
    /// Of the stream it follows (`follow_with`).
    pub(crate) limits: Limits,
}

/// Where each axis stands and how fast it goes.
#[derive(Debug, Clone, Copy)]
pub(crate) struct Motion {
    pub x: [f64; AXES],
    pub v: [f64; AXES],
}

/// One step of `PoseFilter` as `propose` plans it: the target of each axis after this step (`tgt`), the span `dt` it is taken over (clamped to
/// `FILTER_DT_MAX_S`) and the motion it ends in (`to`).
#[derive(Debug, Clone, Copy)]
pub(crate) struct Proposal {
    pub tgt: [f64; AXES],
    pub dt: f64,
    pub to: Motion,
}

/// How far an axis at speed `v` goes in `dt` of shedding at `a`, and how fast it still goes then: it rests from where it stops.
pub(crate) fn shed(v: f64, a: f64, dt: f64) -> (f64, f64) {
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

impl Default for PoseFilter {
    fn default() -> Self {
        Self::new()
    }
}

impl PoseFilter {
    /// A filter for a steady tick stream: every tick is the spacing of the one before (a window of one spacing, whatever it is).
    pub fn new() -> Self {
        Self {
            x: [0.0; AXES],
            v: [0.0; AXES],
            tgt: [f64::NAN; AXES],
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
            limits: Limits::near_home(1.0),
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
    pub(crate) fn rho_max(&self) -> f64 {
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
    pub(crate) fn dt_min(&self, dt: f64) -> f64 {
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

    pub fn reset(&mut self, pose: [f64; AXES]) {
        self.x = pose;
        self.v = [0.0; AXES];
        self.tgt = [f64::NAN; AXES];
        self.hist = None;
        self.plan_tgt = None;
    }

    /// The crank gains of the stream that starts, those of the cone it is certified in; `None`: of a stream with no region.
    pub(crate) fn follow_with(&mut self, gains: Option<[f64; AXES]>) {
        self.limits = gains.map_or(Limits::near_home(self.rho_max()), Limits::of_cone);
    }

    pub fn is_moving(&self) -> bool {
        self.v.iter().any(|&v| v.abs() > 1e-3)
    }

    pub fn step(&mut self, target: &[f64; AXES], dt: f64) -> [f64; AXES] {
        let Some(p) = self.propose(target, dt) else {
            return self.x;
        };
        self.advance(&p, &p.to)
    }

    /// What a step would do under the budget the gains share: the targets, and the motion of each axis at the end of it. (Counts the spacing and
    /// the shortfalls, as the step itself does.) `None`: the step is not taken.
    pub(crate) fn propose(&mut self, target: &[f64; AXES], dt: f64) -> Option<Proposal> {
        if !dt.is_finite() || dt <= 0.0 {
            return None;
        }
        self.count_spacing(dt);
        let dt = dt.min(FILTER_DT_MAX_S);
        let mut tgt = self.tgt;
        let mut active = [false; AXES];
        for i in 0..AXES {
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
        for i in 0..AXES {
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
            let v_target = v_target.clamp(-self.limits.v_max[i], self.limits.v_max[i]);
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
        tgt: &[f64; AXES],
        active: &[bool; AXES],
        lim: &[f64; AXES],
        dt_min: f64,
    ) -> [f64; AXES] {
        let mut ratio = f64::INFINITY;
        for i in 0..AXES {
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
        tgt: &[f64; AXES],
        active: &[bool; AXES],
        lim: &[f64; AXES],
        dt_min: f64,
    ) -> [f64; AXES] {
        let mut ratio = f64::INFINITY;
        for i in 0..AXES {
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
    pub(crate) fn advance(&mut self, p: &Proposal, to: &Motion) -> [f64; AXES] {
        (self.x, self.v) = (to.x, to.v);
        self.tgt = p.tgt;
        self.x
    }

    /// Smoothly decelerate velocity to zero, each axis at least at the deceleration its stop short of the last target was planned with, and the
    /// moving axes together at the budget; returns `(pose, stopped)`.
    pub fn brake(&mut self, dt: f64) -> ([f64; AXES], bool) {
        self.brake_scaled(dt, 1.0)
    }

    /// `brake`, shedding at what the stop planned owes (`need`) and `sigma` of what the allowance gives above it: 1 is the brake, 0 the gentlest
    /// stop that still ends at the target (`crank_check`).
    pub(crate) fn brake_scaled(&mut self, dt: f64, sigma: f64) -> ([f64; AXES], bool) {
        if !dt.is_finite() || dt <= 0.0 {
            return (self.x, !self.is_moving());
        }
        self.count_spacing(dt);
        let dt = dt.min(FILTER_DT_MAX_S);
        let mut active = [false; AXES];
        for i in 0..AXES {
            active[i] = self.v[i].abs() > ACTIVE_EPS;
        }
        let dt_min = self.dt_min(dt);
        let tgt = self.tgt;
        let mut lim = self.allowances(&tgt, &active, dt_min);
        if sigma < 1.0 {
            for i in 0..AXES {
                let need = self.need(i, tgt[i], dt_min).min(lim[i]);
                lim[i] = need + sigma * (lim[i] - need);
            }
        }
        let lim = self.coordinated_brake(&tgt, &active, &lim, dt_min);
        let mut moving = false;
        for i in 0..AXES {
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
    pub(crate) fn stop(&self, i: usize, target: f64, dt_min: f64) -> (f64, bool) {
        let v = self.v[i].abs();
        if v <= ACTIVE_EPS || !target.is_finite() {
            return (0.0, true);
        }
        let e = (target - self.x[i]) * self.v[i].signum() + AT_TARGET;
        let a = self.limits.a_max[i];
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
    pub(crate) fn crank_accel_est(&self, acc: &[f64; AXES]) -> f64 {
        (0..AXES).map(|j| self.limits.gains[j] * acc[j].abs()).sum()
    }

    /// How long, at most, a speed across the segment to `tgt` goes on moving the pose off it (s): the time the filter takes to cover the distance to
    /// `tgt` under the allowances it is held to (`allowed`, as `propose` takes them), or `1 / omega`, the tracker's own time to shed a speed
    /// where the allowances do not bind (a critically damped tracker moves a speed `v` at most `v / (e omega)` off its line). While they bind, the
    /// tracker's demand `omega^2 e` is cut to the allowance of each axis together (`coordinated`), and no part of it goes to the speed across:
    /// it persists to the target (#1539, measured: ray 100, 60 ticks). `tube.rs` prices a turn by it. `dist` and `dir` are the distance to `tgt`
    /// and the unit direction of the segment in the scaled space of the ball metric (`scale`), `v_along` the speed along it.
    #[cfg(machine = "stewart")]
    pub(crate) fn traverse_time(
        &self,
        tgt: &[f64; AXES],
        dt: f64,
        scale: &[f64; AXES],
        dist: f64,
        dir: &[f64; AXES],
        v_along: f64,
    ) -> f64 {
        let dt = dt.min(FILTER_DT_MAX_S);
        let dt_min = self.dt_min(dt);
        let mut active = [false; AXES];
        for i in 0..AXES {
            active[i] = self.v[i].abs() > ACTIVE_EPS || (tgt[i] - self.x[i]).abs() > ACTIVE_EPS;
        }
        let lim = self.allowed(tgt, &active, dt_min);
        // the acceleration along `dir` the allowances give: axis `i` takes `a |dir_i| / scale_i`
        let mut a = f64::INFINITY;
        for i in 0..AXES {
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
    pub(crate) fn planned_stop(&self, tgt: &[f64; AXES], dt_min: f64) -> [f64; AXES] {
        std::array::from_fn(|i| {
            if tgt[i].is_finite() {
                self.need(i, tgt[i], dt_min)
            } else {
                self.limits.a_max[i].min(self.v[i].abs() / dt_min)
            }
        })
    }

    /// Per-axis acceleration allowances (mm/s^2, deg/s^2) such that, with each axis allowed at least its `need`, the `active` axes together stay
    /// within the crank-acceleration budget: the rest of the budget is shared by the active axes in one proportion of what they could use above
    /// their need. An axis that starts or speeds up gets only that; one that is braking is never taken below what it owes.
    fn allowances(&mut self, tgt: &[f64; AXES], active: &[bool; AXES], dt_min: f64) -> [f64; AXES] {
        let lim = self.allowed(tgt, active, dt_min);
        for i in 0..AXES {
            if active[i] {
                let (need, feasible) = self.stop(i, tgt[i], dt_min);
                if lim[i] < need || !feasible {
                    self.shortfalls += 1;
                }
            }
        }
        lim
    }

    fn allowed(&self, tgt: &[f64; AXES], active: &[bool; AXES], dt_min: f64) -> [f64; AXES] {
        let mut need = [0.0; AXES];
        let mut room = [0.0; AXES];
        for i in 0..AXES {
            if active[i] {
                need[i] = self.need(i, tgt[i], dt_min);
                room[i] = self.limits.a_max[i] - need[i];
            }
        }
        let owed = self.crank_accel_est(&need);
        if owed > self.limits.budget * (1.0 + BUDGET_EQUALITY) {
            // not payable (a target that jumped): all the budget goes to the stops, in proportion to what they owe
            return need.map(|n| n * (self.limits.budget / owed));
        }
        if owed >= self.limits.budget {
            // A stop planned at the whole budget owes the next tick the whole budget (`need` is exact), so `owed == budget` is the design, and
            // rounding puts it on either side. Cutting the stop by the rounding (`budget / owed`, one part in 1e-12) leaves
            // the next tick a little more to stop, which cuts it more: the cut grew from 1e-12 to 7e-4 over one stop (#1495). Paid whole.
            return need;
        }
        let pool = self.crank_accel_est(&room);
        let s = if pool > self.limits.budget - owed {
            (self.limits.budget - owed) / pool
        } else {
            1.0
        };
        // (an axis that is not `active` is at its target and still: it is allowed nothing, so the budget the active axes share is the whole of it
        // that is spent; an allowance outside the sum is a deceleration the next tick owes that nothing paid for, #1495)
        let mut lim = [0.0; AXES];
        for i in 0..AXES {
            if active[i] {
                lim[i] = need[i] + s * (self.limits.a_max[i] - need[i]);
            }
        }
        lim
    }
}

/// How far (relative) the crank acceleration the planned stops owe may stand above the budget and still be paid whole: rounding, not a change
/// in the budget (the stops' arithmetic has errors of 1e-15 per tick; 1e-9 is six orders above, and nothing real changes the budget by that
/// little: the guard stands 14% over it).
pub(crate) const BUDGET_EQUALITY: f64 = 1e-9;

/// A braking axis at or under this speed (`PoseFilter::is_moving`'s threshold) has stopped.
pub(crate) const STOPPED_V: f64 = 1e-3;

/// How near its target (mm, deg) a stop ends that ends at it: above what the arithmetic of a pose rounds, under anything a crank follows.
const AT_TARGET: f64 = 1e-10;

/// An axis with a speed or a distance to its target above this (mm, deg, per second) counts as one the acceleration budget is shared among.
const ACTIVE_EPS: f64 = 1e-6;

#[cfg(all(test, machine = "stewart"))]
mod tests;
