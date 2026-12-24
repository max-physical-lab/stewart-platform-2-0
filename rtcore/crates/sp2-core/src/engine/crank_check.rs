//! The check of what the cranks will be asked: the board's own reading, taken before a step is.
//!
//! The pose filter (`modes.rs`) shares a crank-acceleration budget among the pose axes by first-order gains. That is an estimate: off a certified
//! region the gains are fixed ones, and in the motion space the host certifies a column's real gain is up to 5.35 times the assumed one; and the
//! curvature term `J' xdot` is in neither (max-physical-lab/stewart-platform-2-0#1515). The board checks neither estimate: it reads the second
//! difference of the cranks it is sent (`safety::accel::guard_reading`). `PoseFilter::step_with` takes a step only if that reading, over this step and
//! over the stop the filter could then make (`brake_step`, repeated: each step sheds as hard as the allowance gives, less where the reading over the
//! cap wants it, never less than what the stop at the target owes, `need`, and ending at rest), stays under the budget; where it would not, it takes
//! the largest part of the step's acceleration for which it does. A balance's step also ends at a speed at which the longest frame turns no crank further
//! than `V_G` does, so that no frame is a jump to the engine's own guard however late it comes (`tag_grid`), and leaves it a stop that ends in the cone
//! (`straight_stop`). `brake_with` is that same `brake_step` for a brake.
//!
//! The invariant (recursive feasibility): once a stop plan holds, some verified plan holds on every later tick. A plan is the filter's own braking
//! steps toward the target it was made for (`plan_tgt`), every one read under the cap, ending at rest. Its next step does not depend on where
//! the target has moved since, so it is always a candidate (`tail_step`: it, or else the ladder's hardest level toward the new target; each taken
//! at this tick's own spacing and the stop after it verified again from where it leaves the filter). A step the check refuses is replaced by that
//! one, or by the largest blend of the two that passes; `crank_shortfalls` counts the steps for which neither exists. Without the kept plan the
//! levels of two ticks are not the same steps (the target moved), the plan made on one tick had no step on the next, and a stream into the steep
//! band of the reach's edge lost every plan 0.26 mm from it (the reading climbed to 5357 deg/s^2). In a certified region there is nothing to keep: any
//! stop in it is as good as one at the target, so the plan is the straight stop from wherever the filter is. It holds at every spacing, for no step in the
//! region, the stop's or another, accelerates a crank past `A_G` at any instant (`TiltRegion::gains`), and a reading is a mean of that acceleration.
//!
//! What it covers: this step, exactly (the tick's own spacing and the last two cranks it sent); the stop that follows, in steps of the tick's
//! own spacing (a step longer than the window's greatest is taken in the greatest), each one the filter's own `brake_scaled`, ending at rest within
//! `PLAN_STEPS` (a stop that does not is no plan). A step out of the reach is not taken; a stop that leaves it ends there, at rest, as the engine
//! sends it (`held_or`). Every plan step is read under the stream's budget (`PoseFilter::budget`), so a later tick at the spacing the plan was made
//! at passes: this is proved. A tick at another spacing verifies its stop anew. Where the work runs out first (`crank_unverified`), what stands is
//! that the poses sent are samples of one path, whose reading at any spacing is a mean of the same crank acceleration (`tag_grid`). Measured on 52
//! certified rays, at seven patterns of spacings that change from tick to tick or stall (0.63 to 12 ms): no trip, no shortfall, 2994 deg/s^2 at
//! most. On two REAL balance streams, across the whole tilt cone and toward targets that jump anywhere in it, at spacings to 25 ms: every step
//! verified, 4398 at most (`tests/tube_region.rs`, `cone_ball.rs`). What it does not cover: a spacing that changes within half a millimetre of the reach's edge
//! (max-physical-lab/stewart-platform-2-0#1518), nearer to it than any certified pose stands, where a crank's acceleration varies too much within one
//! step; what the engine adds after the filter (the zero trim and the source switch's blend, both inside the reserve `A_G` already holds back).

use std::cell::Cell;

use crate::LEGS;
use crate::kin::CrankIK;
use crate::safety::accel::guard_reading;
use crate::tag_grid::{A_G, FILTER_DT_MAX_S};

use super::modes::{Motion, PoseFilter, Proposal, shed};
use super::tube::AIM_MM;

/// The kinematics the check asks: the crank angles (rad) of a pose. `None`: not reachable.
pub trait CrankMap {
    fn cranks(&self, pose: &[f64; LEGS]) -> Option<[f64; LEGS]>;

    /// Whether the work this check may do is spent (`Meter`): a verification that finds it so is not a verification, and its candidate is not taken.
    fn exhausted(&self) -> bool {
        false
    }

    /// How far (mm) `x` stands from the region the filter may go anywhere in; `None`: it is certified no more than the way to its target.
    fn off_region(&self, _x: &[f64; LEGS]) -> Option<f64> {
        None
    }
}

impl CrankMap for CrankIK {
    fn cranks(&self, pose: &[f64; LEGS]) -> Option<[f64; LEGS]> {
        let (q, ok) = self.reach(pose, None, None);
        (ok.iter().all(|&b| b) && q.iter().all(|v| v.is_finite())).then_some(q)
    }
}

/// The work one tick may spend on verifying, in inverse-kinematics solves (what a verification is made of: `brake_step` is at most
/// `SIGMAS.len()` of them, a stop at most `PLAN_STEPS` of those). It never changes what is safe: a step is taken only after it is verified
/// and the tail is always affordable (`TAIL_IK`, outside the budget), so where the work runs out the check takes the kept plan's next step. The budget is a
/// performance choice with an objective, and a ceiling the machine sets.
///
/// The objective: the smallest budget with no measured loss of speed or arrival on the 312 certified rays (800 Hz, runtime window; raw in
/// felix `~/sp2-state/raw-keep/1498/1515/rays_budget_curve.txt`). The curve (peak-speed ratio against main, p10/p50/p90 are 1/1/1 at every point):
///
/// | `WORK_IK` | slowest ray's speed ratio | arrival delta p50/p90/max (ticks) | ticks the work ran out (rays) |
/// |---|---|---|---|
/// | 1729 | 0.915 | 0 / 18 / 59 | 70 (10) |
/// | 864 | 0.915 | 0 / 18 / 59 | 1116 (49) |
/// | 432 | 0.904 | 0 / 18 / 60 | 3316 (101) |
/// | 216 | 0.842 | 0 / 18 / 104 | 5203 (114) |
///
/// 864 is the smallest with no loss.
///
/// The ceiling: one period (`TICK_S`, 800 Hz) less the most the daemon does around `engine.step` (`W_OTHER_S`), over the most one solve costs
/// together with the rest of a verification (`C_IK_S`), less what a tick makes beyond its budget (`OVERSHOOT_IK`), on the machine that runs the
/// daemon (felix, M3) as the oscar (M4) measurement times the single-core ratio. A compute of at most one period never lengthens the lateness
/// the loop tolerates (it rebases at `LATE_REBASE_FRACTION` of a period), so a tick at the ceiling cannot by itself move the tag grid.
///
/// The measurements (oscar M4 Air, release, `jobdesk --alone`, nothing else queued; raw in felix `~/sp2-state/raw-keep/1498/1515/`):
/// - `W_OTHER_S`: the daemon's whole `control_step` (intake, the step, the three queue pushes, the telemetry) with the engine holding and with a pose
///   stream, 60000 ticks each on the baseline engine: longest 32.3 us (`rt_loop::tests`, a throwaway `zz_w_other`).
/// - `C_IK_S`: the tick time over the solves it made, over the 312 certified rays (78000 ticks), worst of three runs among the ticks of 1500
///   solves or more (the size of a tick that spends the budget): 0.559 us (0.342, 0.336 and 0.559 us in the three; the 0.559 holds an OS
///   interruption, kept). Ticks of fewer solves spend a larger share on the fixed cost of a tick, which `W_OTHER_S` holds.
/// - `FELIX_SLOWDOWN`: Geekbench 6 single core, MacBook Air M4 over M3: 3763 / 3065 = 1.23 (browser.geekbench.com/v6/cpu/compare/11020192?baseline=5221398),
///   3720 / 3108 = 1.20 (CNN Underscored's M4 and M3 Air tests); 1.25 holds both. Felix cannot run a benchmark (out of the executor pool since 12-15).
///
/// Acceptance after the SIM deploy: felix (both hubs running) shows overruns (`TelemetrySnapshot::overruns`) no higher than main's baseline there,
/// and `control_step` under `TICK_S`.
const TICK_S: f64 = 1.0 / 800.0;
const FELIX_SLOWDOWN: f64 = 1.25;
const W_OTHER_S: f64 = 32.3e-6 * FELIX_SLOWDOWN;
const C_IK_S: f64 = 0.559e-6 * FELIX_SLOWDOWN;
const CEILING_IK: u64 = work_ik_for(TICK_S, W_OTHER_S, C_IK_S) - OVERSHOOT_IK;
pub const WORK_IK: u64 = 864;
const _: () = assert!(WORK_IK <= CEILING_IK);
/// The solves kept back for the tail (the plan's next step at both targets: `SIGMAS.len()` levels each) so that a verification which spent the rest
/// still leaves it its step.
const TAIL_IK: u64 = 2 * SIGMAS.len() as u64;

const fn work_ik_for(tick_s: f64, other_s: f64, ik_s: f64) -> u64 {
    ((tick_s - other_s) / ik_s) as u64
}

/// The map as the check sees it within one tick: counts the solves, and is `exhausted` once a verification has used what is left of `limit`
/// after the tail's `TAIL_IK`. The solves made through `raw()` (the tail's, the history's, the step's own cranks) are counted too but never
/// refused: a tick's total is at most `limit + OVERSHOOT_IK` (the last `brake_step` a verification began before it was exhausted: at most
/// `SIGMAS.len() - 1` over the line, and the unmetered ones: `TAIL_IK` for the tail, 1 for the history, 1 for the step's cranks).
struct Meter<'a> {
    map: &'a dyn CrankMap,
    limit: u64,
    spent: Cell<u64>,
    total: Cell<u64>,
    cut: Cell<bool>,
}

/// The solves a tick may make beyond its `limit`, see `Meter`. (A test seam: not part of the API.)
#[doc(hidden)]
pub const OVERSHOOT_IK: u64 = SIGMAS.len() as u64 - 1 + 2;

impl<'a> Meter<'a> {
    fn new(map: &'a dyn CrankMap, limit: u64) -> Self {
        Self {
            map,
            limit,
            spent: Cell::new(0),
            total: Cell::new(0),
            cut: Cell::new(false),
        }
    }

    /// Whether a verification was refused for the budget this tick.
    fn cut(&self) -> bool {
        self.cut.get()
    }

    /// Every solve this tick made, refused or not.
    fn total(&self) -> u64 {
        self.total.get()
    }

    /// The same map without the refusal: the tail's.
    fn raw(&self) -> Raw<'_, 'a> {
        Raw(self)
    }
}

impl CrankMap for Meter<'_> {
    fn cranks(&self, pose: &[f64; LEGS]) -> Option<[f64; LEGS]> {
        self.spent.set(self.spent.get() + 1);
        self.total.set(self.total.get() + 1);
        self.map.cranks(pose)
    }

    fn exhausted(&self) -> bool {
        let out = self.spent.get() >= self.limit.saturating_sub(TAIL_IK);
        if out {
            self.cut.set(true);
        }
        out
    }

    fn off_region(&self, x: &[f64; LEGS]) -> Option<f64> {
        self.map.off_region(x)
    }
}

/// `Meter`'s map that is never exhausted (it counts into the same total).
struct Raw<'m, 'a>(&'m Meter<'a>);

impl CrankMap for Raw<'_, '_> {
    fn cranks(&self, pose: &[f64; LEGS]) -> Option<[f64; LEGS]> {
        self.0.total.set(self.0.total.get() + 1);
        self.0.map.cranks(pose)
    }

    fn off_region(&self, x: &[f64; LEGS]) -> Option<f64> {
        self.0.map.off_region(x)
    }
}

/// The plan's next step as `plan_next` finds it: the filter after it, whether that has stopped, the cranks (deg) it leaves, the target its plan is for,
/// and whether the stop after it is verified at this tick's spacing.
struct Next {
    after: PoseFilter,
    stopped: bool,
    q: [f64; LEGS],
    tgt: [f64; LEGS],
    verified: bool,
}

/// `Next` as `step_with` takes it: the motion the step ends in, in place of the filter after it.
struct Tail {
    to: Motion,
    q: [f64; LEGS],
    tgt: [f64; LEGS],
    verified: bool,
}

/// The last two cranks the check saw (deg): the angles, the speed they were reached at (deg/s) and over which span (s).
#[derive(Debug, Clone, Copy)]
pub(super) struct Hist {
    q_deg: [f64; LEGS],
    v_deg_s: [f64; LEGS],
    dt: f64,
}

/// A stop is checked in steps of the tick's spacing, for this many of them at most; one that is not at rest by then is no plan (0.3 s to 0.6 s at
/// the runtime window's shortest spacings).
const PLAN_STEPS: usize = 512;
/// Bisections of the blend from the tail's step toward the proposal: the part that passes is known to 2^-6 = 1/64 of the way, from below (the part
/// taken is one that was read and passed, never one between two readings).
const BISECT: usize = 6;
/// The fractions of what the allowance gives above what the stop owes that a braking step tries, hardest first; the last is the stop that owes least.
const SIGMAS: [f64; 5] = [1.0, 0.5, 0.25, 0.125, 0.0];

/// The share of its budget the straight stop of a balance is planned at (`PoseFilter::straight_stop`), so that the board reads no more than the whole at any
/// spacing: the cranks' own curvature, up to 2.5 % of it at the greatest speed, comes on top of what the gains give (`region.rs` tests sweep the cones).
const STRAIGHT_SHARE: f64 = 0.97;

/// How far (relative) a reading may stand over its cap and still pass: rounding. A step cut to the cap leaves the stop after it reading the
/// cap on the next tick, at equality by design (as `BUDGET_EQUALITY` in `modes.rs`): one part in 1e9 is six orders over the arithmetic's errors.
const READING_EQUALITY: f64 = 1e-9;

/// Whether any leg's reading is over `cap` (or not a number).
fn over(read: &[f64; LEGS], cap: f64) -> bool {
    read.iter()
        .any(|r| r.is_nan() || *r > cap * (1.0 + READING_EQUALITY))
}

fn degrees(q: [f64; LEGS]) -> [f64; LEGS] {
    q.map(f64::to_degrees)
}

/// The cranks (deg) the engine sends for the pose `x`, and whether it holds there: an unreachable pose is not sent; the engine sends the last cranks
/// again and resets the filter to rest (`ControlEngine::command_pose`), so the board reads that step as a stop dead (`hist`'s speed over the
/// spacing), and what follows is a filter at rest, which holds.
fn held_or(map: &dyn CrankMap, x: &[f64; LEGS], hist: &Hist, stopped: bool) -> ([f64; LEGS], bool) {
    match map.cranks(x) {
        Some(q) => (degrees(q), stopped),
        None => (hist.q_deg, true),
    }
}

/// `from + s (to - from)`: from one place and speed, a motion whose acceleration is that blend of theirs at every instant.
fn blend(from: &Motion, to: &Motion, s: f64) -> Motion {
    let of = |a: &[f64; LEGS], b: &[f64; LEGS]| std::array::from_fn(|i| a[i] + s * (b[i] - a[i]));
    Motion {
        x: of(&from.x, &to.x),
        v: of(&from.v, &to.v),
    }
}

impl PoseFilter {
    /// The steps `step_with` and `brake_with` took although the gentlest stop failed the check too: no stop that ends at the target reads under
    /// the cap from there, and the board's guard is what stands. Zero for any target the filter can follow from where it is (a stream that leaves
    /// the reachable set at speed, or a target jumped behind the axis, is what raises it).
    pub fn crank_shortfalls(&self) -> u64 {
        self.crank_shortfalls
    }

    /// The steps `step_with` took on the plan's next step, no other passing the check.
    pub fn crank_tail(&self) -> u64 {
        self.crank_tail
    }

    /// The steps `step_with` and `brake_with` took with less than they planned, for the check.
    pub fn crank_limited(&self) -> u64 {
        self.crank_limited
    }

    /// The ticks on which a verification was refused for the work budget (`WORK_IK`): the step taken was the plan's, or the best blend verified before it ran out.
    pub fn crank_budget_out(&self) -> u64 {
        self.crank_budget_out
    }

    /// The most solves any one tick spent on verifying (up to the tail's `TAIL_IK` over the budget the verifications keep to).
    pub fn crank_work_max(&self) -> u64 {
        self.crank_work_max
    }

    /// The steps taken on a plan not verified at their own spacing: the spacing changed from the plan's and the budget did not reach the proof (#1518).
    pub fn crank_unverified(&self) -> u64 {
        self.crank_unverified
    }

    /// The steps taken at a spacing outside the declared window since this filter was made (always 0 for a steady stream).
    pub fn spacing_violations(&self) -> u64 {
        self.spacing_violations
    }

    /// The number of (tick, axis) pairs where the allowance was below what the axis's planned stop owes: zero whenever the targets and the
    /// spacings stay as declared (a stop planned on one tick is payable on every later one), and the only thing that makes it grow is a
    /// target that jumped; a stop that no deceleration up to `a_max` makes (`stop`, #1514) counts too, though
    /// the budget pays what `need` asks of it. A stop planned on the whole allowance and paid less goes past its target (#1495).
    pub fn shortfalls(&self) -> u64 {
        self.shortfalls
    }

    /// `step`, with the crank check: the step's acceleration is cut back (toward the plan's next step) as far as the board's reading of the step,
    /// and of the stop after it, needs to stay under the budget.
    pub fn step_with(&mut self, target: &[f64; LEGS], dt: f64, raw: &dyn CrankMap) -> [f64; LEGS] {
        self.step_within(target, dt, raw, WORK_IK)
    }

    /// `step_with` with a tick's work set to `work_ik` solves (a test's way to make the budget run out; not part of the API).
    #[doc(hidden)]
    pub fn step_within(
        &mut self,
        target: &[f64; LEGS],
        dt: f64,
        inner: &dyn CrankMap,
        work_ik: u64,
    ) -> [f64; LEGS] {
        let Some(p) = self.propose(target, dt) else {
            return self.x;
        };
        let meter = Meter::new(inner, work_ik);
        let map: &dyn CrankMap = &meter;
        let raw: &dyn CrankMap = &meter.raw();
        let Some(hist) = self.history(map, p.dt) else {
            self.plan_tgt = None;
            return self.advance(&p, &p.to);
        };
        let room = self.off_region(map).map(|now| now.max(AIM_MM));
        let mut chosen = p.to;
        let mut plan = Some((p.tgt, p.dt));
        let mut q_new = self.check(&p, &p.to, &hist, room, map);
        if q_new.is_none() {
            self.crank_limited += 1;
            if let Some(Tail {
                to: tail,
                q,
                tgt: tail_tgt,
                verified,
            }) = self.tail_step(p.dt, &p.tgt, &hist, raw, map)
            {
                q_new = Some(q);
                let (mut lo, mut hi) = (0.0_f64, 1.0_f64);
                for _ in 0..BISECT {
                    if map.exhausted() {
                        break;
                    }
                    let mid = 0.5 * (lo + hi);
                    if let Some(q) = self.check(&p, &blend(&tail, &p.to, mid), &hist, room, map) {
                        lo = mid;
                        q_new = Some(q);
                    } else {
                        hi = mid;
                    }
                }
                chosen = blend(&tail, &p.to, lo);
                if lo == 0.0 {
                    self.crank_tail += 1;
                    // a step the stop after which was not verified at this spacing leaves no plan to keep: the next tick verifies anew
                    // (and counts it again if it cannot)
                    plan = verified.then_some((tail_tgt, p.dt));
                    if !verified {
                        self.crank_unverified += 1;
                    }
                }
            } else {
                self.crank_shortfalls += 1;
                q_new = None;
                let tgt = self.stop_in_region(raw).unwrap_or(p.tgt);
                chosen = self.gentlest(&tgt, p.dt);
                plan = None;
            }
        }
        let x = self.advance(&p, &chosen);
        let q = q_new.or_else(|| raw.cranks(&x).map(degrees));
        if meter.cut() {
            self.crank_budget_out += 1;
        }
        self.crank_work_max = self.crank_work_max.max(meter.total());
        if room.is_some() {
            plan = plan.map(|(_, h)| (self.straight_stop(), h));
        }
        (self.plan_tgt, self.plan_dt) = plan.map_or((None, 0.0), |(t, h)| (Some(t), h));
        self.hist = q.map(|q| next_hist(&hist, q, p.dt));
        x
    }

    /// `brake`, with the crank check: it takes the plan's next step (a stop that ends at rest, every step of it read under the budget), which
    /// sheds as hard as the allowance gives where the reading lets it; returns `(pose, stopped)`.
    pub fn brake_with(&mut self, dt: f64, inner: &dyn CrankMap) -> ([f64; LEGS], bool) {
        let span = dt.min(FILTER_DT_MAX_S);
        let meter = Meter::new(inner, WORK_IK);
        let raw: &dyn CrankMap = &meter.raw();
        let hist = if dt.is_finite() && dt > 0.0 {
            self.history(&meter, span)
        } else {
            None
        };
        let Some(hist) = hist else {
            return self.brake(dt);
        };
        let tail = self.plan_next(dt, None, &hist, raw, &meter);
        let (after, stopped, q, plan) = match tail {
            Some(Next {
                mut after,
                stopped,
                q,
                tgt,
                verified,
            }) => {
                if !verified {
                    self.crank_unverified += 1;
                }
                after.tgt = self.tgt;
                (after, stopped, q, verified.then_some(tgt))
            }
            None => {
                let mut c = *self;
                c.tgt = self.stop_in_region(raw).unwrap_or(self.tgt);
                let (_, stopped) = c.brake_scaled(dt, 0.0);
                c.tgt = self.tgt;
                let q = raw.cranks(&c.x).map(degrees).unwrap_or(hist.q_deg);
                c.crank_shortfalls += 1;
                (c, stopped, q, None)
            }
        };
        if meter.cut() {
            self.crank_budget_out += 1;
        }
        self.crank_work_max = self.crank_work_max.max(meter.total());
        let counted = (
            self.crank_budget_out,
            self.crank_unverified,
            self.crank_work_max,
        );
        *self = after;
        (
            self.crank_budget_out,
            self.crank_unverified,
            self.crank_work_max,
        ) = counted;
        (self.plan_tgt, self.plan_dt) = plan.map_or((None, 0.0), |t| (Some(t), span));
        self.hist = Some(next_hist(&hist, q, span));
        (self.x, stopped)
    }

    /// The target the verified plan from here is for: the one it was made for, or, at rest (where standing still is a plan whatever the target),
    /// the filter's own.
    fn plan_start(&self) -> Option<[f64; LEGS]> {
        self.plan_tgt
            .or_else(|| self.v.iter().all(|&v| v == 0.0).then_some(self.tgt))
    }

    /// The plan's next step, from here, at this tick's spacing `dt`: the filter after it, whether it has stopped, the cranks (deg) it leaves, the
    /// target its plan is for, and whether the stop after it is verified at this spacing. The kept plan's own next step (toward `plan_start`, in a region
    /// the straight stop's end; read under the plan's cap) when the plan was verified at this spacing: the steps after it are the plan's and were verified
    /// with it (the recursion of the invariant: the filter's braking steps are a function of the state, the cranks it left and the spacing), so this costs
    /// one step. At another spacing, or with no kept plan, the ladder's hardest level toward the plan's target and then, out of a region, toward `fallback`
    /// (this tick's), each with the stop after it verified at `dt` within the work left (`map`); where that is spent the step toward the kept plan's target
    /// (or this tick's, with no kept plan) is taken without a verified stop, flagged: such a step keeps no plan (`step_with`, `brake_with`), so the next
    /// tick verifies anew and counts it again (`crank_unverified`). `None`: no step at all.
    fn plan_next(
        &self,
        dt: f64,
        fallback: Option<&[f64; LEGS]>,
        hist: &Hist,
        raw: &dyn CrankMap,
        map: &dyn CrankMap,
    ) -> Option<Next> {
        let h = dt.min(FILTER_DT_MAX_S);
        let straight = self.stop_in_region(map);
        let kept = straight.or_else(|| self.plan_start());
        let fallback = fallback.filter(|_| straight.is_none());
        let at_rest = self.v.iter().all(|&v| v == 0.0);
        let step = |t: &[f64; LEGS], cap: f64, deep: bool, via: &dyn CrankMap, verified: bool| {
            let mut c = *self;
            c.tgt = *t;
            c.brake_step(dt, hist, cap, deep, via)
                .map(|(after, stopped, q)| Next {
                    after,
                    stopped,
                    q,
                    tgt: *t,
                    verified,
                })
        };
        if let Some(t) = kept.filter(|_| at_rest || self.plan_dt == h)
            && let Some(next) = step(&t, self.limits.budget, false, raw, true)
        {
            return Some(next);
        }
        let deep = kept
            .iter()
            .chain(fallback)
            .find_map(|t| step(t, A_G, true, map, true));
        if deep.is_some() {
            return deep;
        }
        step(&kept.or(fallback.copied())?, A_G, false, raw, false)
    }

    /// `plan_next` as `step_with` asks it: the motion it ends in instead of the filter after it.
    fn tail_step(
        &self,
        dt: f64,
        tgt: &[f64; LEGS],
        hist: &Hist,
        raw: &dyn CrankMap,
        map: &dyn CrankMap,
    ) -> Option<Tail> {
        let next = self.plan_next(dt, Some(tgt), hist, raw, map)?;
        Some(Tail {
            to: Motion {
                x: next.after.x,
                v: next.after.v,
            },
            q: next.q,
            tgt: next.tgt,
            verified: next.verified,
        })
    }

    /// One braking step of `dt` from here: the filter after it, whether it has stopped, and its cranks (deg), at the hardest of `SIGMAS` whose
    /// reading (against `hist`, spacing as given) is under `cap`; `None` where not even the gentlest is.
    fn brake_step(
        &self,
        dt: f64,
        hist: &Hist,
        cap: f64,
        deep: bool,
        map: &dyn CrankMap,
    ) -> Option<(Self, bool, [f64; LEGS])> {
        let span = dt.min(FILTER_DT_MAX_S);
        SIGMAS.iter().find_map(|&sigma| {
            if deep && map.exhausted() {
                return None;
            }
            let mut c = *self;
            let (x, stopped) = c.brake_scaled(dt, sigma);
            let (q, stopped) = held_or(map, &x, hist, stopped);
            let dq: [f64; LEGS] = std::array::from_fn(|i| q[i] - hist.q_deg[i]);
            let vq = dq.map(|d| d / span);
            let read = guard_reading(&dq, span, &hist.v_deg_s, hist.dt);
            // (an axis that stops inside the step moved in it: the tick after, at rest, reads that)
            let rests = || !over(&guard_reading(&[0.0; LEGS], span, &vq, span), cap);
            let holds = !over(&read, cap)
                && if stopped {
                    rests()
                } else {
                    !deep || c.stop_holds(&q, &vq, dt, map)
                };
            holds.then_some((c, stopped, q))
        })
    }

    /// Where the straight stop from here ends: every axis sheds in proportion to its speed, so they come to rest together, on the line the pose moves
    /// along. Its acceleration is the same from here to its end, the whole budget, so it is one path whatever spacings it is sampled at, a brake toward its
    /// end is that stop, and it can be taken from anywhere in a certified cone.
    pub(super) fn straight_stop(&self) -> [f64; LEGS] {
        let lasts = self.crank_accel_est(&self.v) / self.limits.budget;
        std::array::from_fn(|i| self.x[i] + 0.5 * lasts * self.v[i])
    }

    /// The end of the only stop there is in a region, the straight one. `None`: no region.
    fn stop_in_region(&self, map: &dyn CrankMap) -> Option<[f64; LEGS]> {
        map.off_region(&self.x).map(|_| self.straight_stop())
    }

    /// How far (mm) this filter stands from the region, or will at the end of its straight stop if that is farther (the region is convex, so on the way
    /// it is never farther than at one of the two). `None`: no region.
    fn off_region(&self, map: &dyn CrankMap) -> Option<f64> {
        Some(
            map.off_region(&self.x)?
                .max(map.off_region(&self.straight_stop())?),
        )
    }

    /// The history to read the step against: the last step's, or at rest at the filter's own pose where there is none (a hold before it).
    fn history(&self, map: &dyn CrankMap, dt: f64) -> Option<Hist> {
        self.hist.or_else(|| {
            map.cranks(&self.x).map(|q| Hist {
                q_deg: degrees(q),
                v_deg_s: [0.0; LEGS],
                dt,
            })
        })
    }

    /// The gentlest step of `dt` that still ends at `tgt`: each moving axis sheds at what its stop owes; the others go on.
    fn gentlest(&self, tgt: &[f64; LEGS], dt: f64) -> Motion {
        let owed = self.planned_stop(tgt, self.dt_min(dt));
        let to: [(f64, f64); LEGS] = std::array::from_fn(|i| shed(self.v[i], owed[i], dt));
        Motion {
            x: std::array::from_fn(|i| self.x[i] + to[i].0),
            v: to.map(|(_, v)| v),
        }
    }

    /// Whether this filter, at the cranks `q` (deg), goes too fast for the longest frame the board can show: every axis going on as it does for that long,
    /// each counted in full, would turn a crank further than `Limits::speed` does. In full, because in a stop one axis may rest before another, and then no
    /// longer takes from a crank what the other adds. (The frame just made tells less: one of 25 ms can end at twice the speed it had on the way.)
    fn too_fast(&self, q: &[f64; LEGS], map: &dyn CrankMap) -> bool {
        if self.limits.speed.is_infinite() {
            return false;
        }
        let mut turned = [0.0; LEGS];
        for axis in (0..LEGS).filter(|&axis| self.v[axis] != 0.0) {
            let mut ahead = self.x;
            ahead[axis] += self.v[axis] * FILTER_DT_MAX_S;
            let Some(then) = map.cranks(&ahead).map(degrees) else {
                return true;
            };
            for (sum, (a, b)) in turned.iter_mut().zip(then.iter().zip(q)) {
                *sum += (a - b).abs();
            }
        }
        turned
            .iter()
            .any(|&t| t > self.limits.speed * FILTER_DT_MAX_S)
    }

    /// The crank angles (deg) after taking `p` to `to`, if that step neither turns a crank further than the longest frame may nor ends too fast for the next
    /// one, and the board's reading of it and of the stop after it stays under the budget. In a region (`room`: how far off it the filter may be, mm) that
    /// stop is the straight one, and neither the step nor the stop may end farther off.
    fn check(
        &self,
        p: &Proposal,
        to: &Motion,
        hist: &Hist,
        room: Option<f64>,
        map: &dyn CrankMap,
    ) -> Option<[f64; LEGS]> {
        let mut at = *self;
        at.advance(p, to);
        if let Some(room) = room {
            if at.off_region(map).is_none_or(|off| off > room) {
                return None;
            }
            at.tgt = at.straight_stop();
        }
        let q = degrees(map.cranks(&at.x)?);
        let dq: [f64; LEGS] = std::array::from_fn(|i| q[i] - hist.q_deg[i]);
        if dq
            .iter()
            .any(|d| d.abs() > self.limits.speed * FILTER_DT_MAX_S)
            || over(&guard_reading(&dq, p.dt, &hist.v_deg_s, hist.dt), A_G)
            || at.too_fast(&q, map)
        {
            return None;
        }
        at.stop_holds(&q, &dq.map(|d| d / p.dt), p.dt, map)
            .then_some(q)
    }

    /// Whether the stop from here (this filter, as it is) keeps the board's reading under the stream's budget, given the cranks `q` it is at and the
    /// speed `vq` it got there at: braking steps of this tick's spacing `dt`, each the hardest of `SIGMAS` under the budget, till it has stopped (at
    /// rest on every axis, within `PLAN_STEPS`: a stop that does not is no plan).
    fn stop_holds(&self, q: &[f64; LEGS], vq: &[f64; LEGS], dt: f64, map: &dyn CrankMap) -> bool {
        let h = dt.min(FILTER_DT_MAX_S);
        let mut at = *self;
        let mut hist = Hist {
            q_deg: *q,
            v_deg_s: *vq,
            dt: h,
        };
        for _ in 0..PLAN_STEPS {
            if map.exhausted() {
                return false;
            }
            let Some((next, stopped, q)) = at.brake_step(h, &hist, self.limits.budget, false, map)
            else {
                return false;
            };
            hist = next_hist(&hist, q, h);
            at = next;
            if stopped {
                return true;
            }
        }
        false
    }
}

/// The history after a step of `dt` that left the cranks at `q` (deg).
fn next_hist(prior: &Hist, q: [f64; LEGS], dt: f64) -> Hist {
    Hist {
        q_deg: q,
        v_deg_s: std::array::from_fn(|i| (q[i] - prior.q_deg[i]) / dt),
        dt,
    }
}

#[cfg(test)]
mod tests;
