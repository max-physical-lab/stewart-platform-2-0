//! The tube: the chain of certified targets the pose filter moves along (max-physical-lab/stewart-platform-2-0#1539, #1542).
//!
//! The host certifies each stream target by walking it from the last certified one (`host/safety/wallgate.py`): what is certified is the straight
//! chord between two consecutive targets, with the error ball of the certificate around it (`space/error.py` `ERR`: a pose is within `E_MM` of
//! a certified one when `|dc| + RHO angle <= E_MM`, `c` the plate's rotation center; the rotation is about `c`, so `|dc|` is the distance of the
//! translations). The filter's path between two certified poses was *assumed* to stay within that ball. It did not: aimed at the latest target
//! it cuts the corner where the stream turns (15.2 mm), and a brake on a stale stream stopped each axis on its own (13.6 mm).
//!
//! The tube keeps the targets the engine applied, from the filter's own place on them to the latest (`Tube::aim`), and:
//! - gives the filter the farthest of them that a straight chord from the filter reaches inside `AIM_MM` of the chain (the Douglas-Peucker
//!   criterion: every vertex the chord passes is within the radius of it), which for a straight stream is the latest target itself, so the
//!   filter is aimed exactly as without the tube; at a corner it is the corner until the chord past it is within the radius;
//! - counts the ticks the filter stands farther than `E_MM` from the whole chain (`Tube::observe`): the statement the certificate rests on,
//!   measured on every tick, stream or brake. It never vetoes: a stop forced on the filter would break the acceleration guard
//!   (`crank_check`'s veto is sound because a verified tail exists; there is none for a position).
//!
//! The error ball is split in two terms that add up to `E_MM` by construction: `AIM_MM` for the chord's distance from the chain, `E_MM - AIM_MM`
//! for how far the filter strays from its own chord, which the turn gate bounds (`Tube::turn_ok`: the speed across the chord times the time the
//! filter takes to reach its aim, `PoseFilter::traverse_time`, from the filter's own allowances and bandwidth). Measured on the 312 rays with the
//! 120 Hz stream (raw `~/sp2-state/raw-keep/1539/aim*.out`): the settle time is flat in the radius (p50 918/908/906/906 ticks for 0.17/0.33/0.5/1.0 mm),
//! so the split is picked for the margins, not for speed: equal halves keep the larger of the two terms smallest.
//!
//! A chain is what is certified of a stream nobody knows more about. A curved stream falls behind on it: the filter must be able to stop at the vertex
//! it is aimed at, a chord inside `AIM_MM` of a curve is short, and a short chord is a low speed, so a balance fell up to 1.2 s behind its law. Of a
//! balance more is certified: the whole tilt cone (`region.rs`). With the host's word for the cone (`Tube::enter`) the filter runs in the cone's
//! coordinates, and while it stands in the cone, could brake to rest in it and its target lies in it, it is aimed at the target itself. The cone is convex
//! in those coordinates, so every chord of it is certified, but the filter leaves the chord where its target moves on: roll and pitch then turn at
//! different times. So a step is only taken toward the target if the brake after it still ends in the cone (`in_region`). A target off the cone, or a
//! filter that cannot stop in it, is aimed along the chain as any stream.

use crate::LEGS;
use crate::kin::rot::{DEG, rpy_matrix};
use crate::tag_grid::FILTER_DT_MAX_S;

use super::crank_check::CrankMap;
use super::modes::{BUDGET_EQUALITY, PoseFilter};
use super::region::{InRegion, TiltRegion};

/// The certificate's error ball (`space/error.py:36`): `e` mm of part motion, `rho` mm per radian.
pub const E_MM: f64 = 1.5;
pub const RHO_MM_RAD: f64 = 150.0;
/// The share of `E_MM` the chord the filter takes may stand from the chain: half, so neither term of the ball (chord from chain, filter from chord)
/// is the one that runs out first. The cost of the radius was measured, not assumed: settle time on the 312 corner rays is flat in it (jobs 34997-35000,
/// radius 0.17/0.33/0.50/1.00 mm: p50 918/908/906/906 ticks, p90 1080/1062/1052/1052; the largest distance from the host's polyline 1.02/1.01/0.97/0.87 mm
/// of the 1.5 mm ball, 0 ticks outside), and the filter's bandwidth does not move it (omega 1/80/135/400 rad/s, jobs 34983-90 and 34995: 0 outside the
/// ball, largest distance 0.49/0.98/0.97/0.99 mm), so nothing but the margin is left to choose by.
pub const AIM_MM: f64 = E_MM / 2.0;
/// The share of what the chord leaves of the ball, `E_MM - AIM_MM`, that a turn may use (the bound `v_across * traverse_time` is a ceiling: the
/// speed across is shed on the way, not carried to the end of it).
pub const TURN_SHARE: f64 = 1.0;
/// The targets the tube keeps (from the filter's place to the latest): a stream of 120 Hz at 2 s of lag (the filter at its least bandwidth, 1 rad/s: a lag of 2/omega) is 240.
pub const CHAIN_CAP: usize = 256;
/// A target this near (ball metric, mm) the last but one replaces the last: a stream held or crawling adds no vertices.
const SAME_MM: f64 = 0.01;
/// The ticks a brake is followed for to where it stops (0.6 s at 800 Hz): one that lasts longer is not known to stop in the region.
const STOP_TICKS: usize = 512;

type Pose = [f64; LEGS];

/// The ball metric between two poses: `|d xyz| + RHO angle(R_a, R_b)`.
pub fn ball_dist(a: &Pose, b: &Pose) -> f64 {
    ball_dist_at(a, b, RHO_MM_RAD)
}

/// `ball_dist` with `rho` mm per radian.
pub(super) fn ball_dist_at(a: &Pose, b: &Pose, rho: f64) -> f64 {
    let dc = ((a[0] - b[0]).powi(2) + (a[1] - b[1]).powi(2) + (a[2] - b[2]).powi(2)).sqrt();
    let ra = rpy_matrix(a[3], a[4], a[5]);
    let rb = rpy_matrix(b[3], b[4], b[5]);
    // trace(Ra^T Rb) = sum of the elementwise products
    let tr: f64 = (0..9).map(|i| ra[i] * rb[i]).sum();
    let ang = ((tr - 1.0) * 0.5).clamp(-1.0, 1.0).acos();
    dc + rho * ang
}

fn scale(rho: f64) -> [f64; LEGS] {
    let k = rho * DEG;
    [1.0, 1.0, 1.0, k, k, k]
}

/// The distance (ball metric) of `x` from the segment `a`-`b` (poses interpolated linearly, as the host's chord is): at the point of the segment
/// nearest in the scaled coordinates, so an upper bound of the least distance (equal to first order, and the error of it is second order in the angles).
pub fn dist_to_segment(x: &Pose, a: &Pose, b: &Pose) -> f64 {
    dist_to_segment_at(x, a, b, RHO_MM_RAD)
}

/// `dist_to_segment` with `rho` mm per radian.
fn dist_to_segment_at(x: &Pose, a: &Pose, b: &Pose, rho: f64) -> f64 {
    let k = scale(rho);
    let (mut dd, mut xd) = (0.0, 0.0);
    for i in 0..LEGS {
        let d = (b[i] - a[i]) * k[i];
        dd += d * d;
        xd += d * (x[i] - a[i]) * k[i];
    }
    let t = if dd > 1e-24 {
        (xd / dd).clamp(0.0, 1.0)
    } else {
        0.0
    };
    let q: Pose = std::array::from_fn(|i| a[i] + t * (b[i] - a[i]));
    ball_dist_at(x, &q, rho)
}

/// Whether the filter can still stop at `tgt` on a step of `dt`: every axis on its own (`PoseFilter::stop`), and all of them together within the
/// crank-acceleration budget they share. Each axis alone is held to its own most (`a_max`), so three that each just stop owe more than the budget pays.
fn can_stop_at(f: &PoseFilter, tgt: &Pose, dt: f64) -> bool {
    let dt = dt.min(FILTER_DT_MAX_S);
    let dt_min = f.dt_min(dt);
    let stops: [(f64, bool); LEGS] = std::array::from_fn(|i| f.stop(i, tgt[i], dt_min));
    stops.iter().all(|s| s.1)
        && f.crank_accel_est(&stops.map(|s| s.0)) <= f.limits.budget * (1.0 + BUDGET_EQUALITY)
}

/// Where the filter comes to rest if it brakes from here in steps of `dt`; `None`: not within `STOP_TICKS`, or by a pose that is not `inside`.
fn stops_at(f: &PoseFilter, dt: f64, inside: impl Fn(&Pose) -> bool) -> Option<Pose> {
    let mut f = *f;
    (0..STOP_TICKS)
        .map(|_| f.brake(dt))
        .take_while(|(x, _)| inside(x))
        .find_map(|(x, stopped)| stopped.then_some(x))
}

/// A tick on which the filter stood outside the tube (`Tube::observe`): where, and how far from the chain (mm, ball metric).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TubeExit {
    pub pose: Pose,
    pub dist: f64,
}

/// The chain of targets and what is counted on it. The chain and the filter it aims are in the coordinates of `region` (none: the pose's own).
#[derive(Debug, Clone)]
pub struct Tube {
    pts: [Pose; CHAIN_CAP],
    /// When each vertex was received (s, the clock of `aim`'s `rx_s`): a target sent again at the same place is the newer one.
    rx_s: [f64; CHAIN_CAP],
    len: usize,
    /// The vertex the filter was aimed at on the last tick: the aim never falls back behind it (a stop planned for it cannot be unplanned).
    aim_idx: usize,
    /// When the vertex `aim` last returned (not the end of a brake) was received: kept beside `aim_idx`, which moves on when the chain behind the filter
    /// is cut.
    aimed_rx_s: f64,
    aim_mm: f64,
    margin: f64,
    /// The cone whose coordinates the filter runs in, and whether the stream now aimed is certified for it (`certify`).
    region: Option<TiltRegion>,
    in_force: bool,
    /// Whether the last target was followed inside the region (`in_region`): the chain is then that target alone.
    direct: bool,
    /// The ball metric's mm per radian in the coordinates in use.
    rho: f64,
    exits: u64,
    streaks: u64,
    overflow: u64,
    outside: bool,
}

impl Default for Tube {
    fn default() -> Self {
        Self::new()
    }
}

impl Tube {
    pub fn new() -> Self {
        Self {
            pts: [[0.0; LEGS]; CHAIN_CAP],
            rx_s: [f64::NAN; CHAIN_CAP],
            len: 0,
            aim_idx: 1,
            aimed_rx_s: f64::NAN,
            aim_mm: AIM_MM,
            margin: TURN_SHARE,
            region: None,
            in_force: false,
            direct: false,
            rho: RHO_MM_RAD,
            exits: 0,
            streaks: 0,
            overflow: 0,
            outside: false,
        }
    }

    /// A stream starts at the pose `at`, certified for `region` too if there is one: the filter that follows it is reset to `coords(at)`.
    pub fn enter(&mut self, at: &Pose, region: Option<TiltRegion>) {
        self.region = region;
        self.in_force = region.is_some();
        self.rho = region.map_or(RHO_MM_RAD, |r| r.rho());
        self.aimed_rx_s = f64::NAN;
        self.reset(at);
    }

    /// The stream now aimed is certified for `region`. Where that is not the region of the coordinates, they stay (the filter is moving in them) and
    /// theirs certifies nothing any more.
    pub fn certify(&mut self, region: Option<TiltRegion>) {
        self.in_force = region.is_some() && region == self.region;
    }

    /// The region the coordinates are of, in force or not.
    pub fn region(&self) -> Option<TiltRegion> {
        self.region
    }

    /// Whether the filter follows no corner any more: it is on the way to the latest target, or at it.
    pub fn caught_up(&self) -> bool {
        self.len <= 2
    }

    /// The coordinates the filter runs in, of `pose`; and the pose of such coordinates.
    pub fn coords(&self, pose: &Pose) -> Pose {
        self.region.map_or(*pose, |r| r.coords(pose))
    }

    pub fn pose(&self, coords: &Pose) -> Pose {
        self.region.map_or(*coords, |r| r.pose(coords))
    }

    /// Calls `f` with the kinematics `ik` as the filter asks it: in its own coordinates.
    pub fn with_map<T>(&self, ik: &dyn CrankMap, f: impl FnOnce(&dyn CrankMap) -> T) -> T {
        match &self.region {
            None => f(ik),
            Some(region) => f(&InRegion { ik, region }),
        }
    }

    /// The stream restarts at the pose `at`: the chain is that pose alone (the last certified pose, which the first target is certified from). The
    /// age stays the followed command's: a stream that has run out is aimed at nothing newer.
    pub fn reset(&mut self, at: &Pose) {
        self.pts[0] = self.coords(at);
        self.len = 1;
        self.aim_idx = 1;
        self.outside = false;
        self.direct = false;
    }

    /// The ticks the filter stood farther than `E_MM` from the chain (the whole run, not only a streak).
    pub fn exits(&self) -> u64 {
        self.exits
    }

    /// The excursions: runs of ticks outside the tube (each is told once, `observe`).
    pub fn streaks(&self) -> u64 {
        self.streaks
    }

    /// The targets dropped from the chain's start for want of room (zero for a stream within `CHAIN_CAP` targets of lag).
    pub fn overflow(&self) -> u64 {
        self.overflow
    }

    /// How old the command the filter follows is at `now` (s, the clock of `aim`'s `rx_s`): the time since the vertex it is aimed at was
    /// received, so it grows when the aim falls behind on the chain, when the filter brakes to stay in the region instead of going to the target
    /// (`in_region`: the last one it went to is still the one followed), and when no newer target comes. NaN before a target is aimed at.
    pub fn aim_age_s(&self, now: f64) -> f64 {
        now - self.aimed_rx_s
    }

    fn push(&mut self, target: &Pose, rx_s: f64) {
        self.push_vertex(target);
        self.rx_s[self.len - 1] = rx_s;
    }

    fn push_vertex(&mut self, target: &Pose) {
        if self.len == 0 {
            self.pts[0] = *target;
            self.len = 1;
            return;
        }
        if self.len >= 2 && ball_dist_at(target, &self.pts[self.len - 2], self.rho) < SAME_MM {
            self.pts[self.len - 1] = *target;
            return;
        }
        if ball_dist_at(target, &self.pts[self.len - 1], self.rho) < SAME_MM {
            self.pts[self.len - 1] = *target;
            return;
        }
        if self.len == CHAIN_CAP {
            self.pts.copy_within(1..CHAIN_CAP, 0);
            self.rx_s.copy_within(1..CHAIN_CAP, 0);
            self.len -= 1;
            self.aim_idx = self.aim_idx.saturating_sub(1).max(1);
            self.overflow += 1;
        }
        self.pts[self.len] = *target;
        self.len += 1;
    }

    /// The distance of `x` from the chain's segment `i`.
    fn off_segment(&self, x: &Pose, i: usize) -> f64 {
        dist_to_segment_at(x, &self.pts[i], &self.pts[i + 1], self.rho)
    }

    /// The segment the filter is on: the nearest to `x`, from the one it was on forward; the chain before it is dropped.
    fn advance(&mut self, x: &Pose) {
        if self.len < 2 {
            return;
        }
        let mut s = 0;
        let mut d = self.off_segment(x, 0);
        while s + 2 < self.len {
            let n = self.off_segment(x, s + 1);
            if n > d {
                break;
            }
            d = n;
            s += 1;
        }
        if s > 0 {
            self.drop_before(s);
        }
    }

    /// Drops the chain up to the latest segment the filter stands on (within `AIM_MM`), if it can still stop at that segment's end and turn onto it.
    ///
    /// `advance` walks forward only while the next segment is nearer, so where the chain doubles back on itself (a hand reversing) it stays on the
    /// branch it came by, while the aim may already lie on the way back: the filter arrives at its aim and every farther chord is refused for the
    /// turning point it no longer has to visit. The certificate bounds where the filter is, not which vertices it passes: from within `AIM_MM` of a
    /// later segment the chord to its end is within `AIM_MM` of it too, by convexity.
    fn rejoin(&mut self, f: &PoseFilter, dt: f64) {
        let latest = (1..self.len.saturating_sub(1)).rev().find(|&s| {
            self.off_segment(&f.x, s) <= self.aim_mm
                && can_stop_at(f, &self.pts[s + 1], dt)
                && self.turn_ok(f, dt, s + 1)
        });
        if let Some(s) = latest {
            self.drop_before(s);
        }
    }

    /// The chain from vertex `s` on.
    fn drop_before(&mut self, s: usize) {
        self.pts.copy_within(s..self.len, 0);
        self.rx_s.copy_within(s..self.len, 0);
        self.len -= s;
        self.aim_idx = self.aim_idx.saturating_sub(s).max(1);
    }

    /// Whether the chord from `x` to vertex `j` stays within `AIM_MM` of the vertices between (the first vertex, 0, is behind the filter).
    fn chord_holds(&self, f: &PoseFilter, dt: f64, j: usize) -> bool {
        self.turn_ok(f, dt, j)
            && (1..j).all(|i| {
                dist_to_segment_at(&self.pts[i], &f.x, &self.pts[j], self.rho) <= self.aim_mm
            })
    }

    /// Whether the filter can turn onto the chord to vertex `j` inside the tube: the speed across the chord (in the scaled space of the ball metric,
    /// where angles count `RHO` per radian) goes on moving the pose off the chord for at most `PoseFilter::traverse_time`, so the distance it adds is
    /// at most `v_across * traverse_time`, which must stay within what the chord leaves of the ball, `E_MM - aim_mm`. A speed along the chord (a
    /// straight stream) turns nothing.
    fn turn_ok(&self, f: &PoseFilter, dt: f64, j: usize) -> bool {
        let k = scale(self.rho);
        let c: Pose = std::array::from_fn(|i| (self.pts[j][i] - f.x[i]) * k[i]);
        let vs: Pose = std::array::from_fn(|i| f.v[i] * k[i]);
        let cc: f64 = c.iter().map(|a| a * a).sum();
        let along = if cc > 1e-24 {
            c.iter().zip(&vs).map(|(a, b)| a * b).sum::<f64>() / cc
        } else {
            0.0
        };
        let across2: f64 = (0..LEGS).map(|i| (vs[i] - along * c[i]).powi(2)).sum();
        if across2 <= 1e-12 || cc <= 1e-24 {
            return true;
        }
        let dist = cc.sqrt();
        let dir: Pose = std::array::from_fn(|i| c[i] / dist);
        let v_along = along * dist;
        let t = f.traverse_time(&self.pts[j], dt, &k, dist, &dir, v_along);
        across2.sqrt() * t <= self.margin * (E_MM - self.aim_mm)
    }

    /// What the filter is aimed at in the region: `target` (coordinates) itself if, one step toward it, the filter could still brake to rest in the
    /// region; the end of its own brake if not. `None`: no region is in force, the target is out of it, or the filter is, or cannot stop in it.
    /// The brake this tick could make is one the last step left it, so wherever in the region the targets jump the filter stays within `AIM_MM` of it (what
    /// the crank check cuts from a step may change where its brake ends: the rest of `E_MM` is the room for that).
    fn in_region(&self, f: &PoseFilter, dt: f64, target: &Pose) -> Option<Pose> {
        let region = self.region.filter(|_| self.in_force)?;
        let inside = |x: &Pose| region.dist(x) <= self.aim_mm;
        if region.dist(target) > SAME_MM || !inside(&f.x) {
            return None;
        }
        let mut next = *f;
        next.step(target, dt);
        stops_at(&next, dt, inside)
            .map(|_| *target)
            .or_else(|| stops_at(f, dt, inside))
    }

    /// What the filter is aimed at on this tick, in its coordinates, for the pose `target` (the latest): inside the region what `in_region` says; else the
    /// target if the chord to it holds, or the farthest vertex whose chord does. `rx_s` is when `target` was received (s), what `aim_age_s` counts from.
    pub fn aim(&mut self, f: &PoseFilter, dt: f64, target: &Pose, rx_s: f64) -> Pose {
        let target = &self.coords(target);
        let x = &f.x;
        if let Some(aim) = self.in_region(f, dt, target) {
            (self.pts[0], self.rx_s[0]) = (*target, rx_s);
            self.len = 1;
            self.aim_idx = 1;
            if aim == *target {
                self.aimed_rx_s = rx_s;
            }
            self.direct = true;
            return aim;
        }
        if self.direct
            && let Some(region) = self.region
        {
            // out of the region: the chain goes on from the cone where the filter stands to the last target taken in it (a chord of the cone)
            (self.pts[1], self.rx_s[1]) = (self.pts[0], self.rx_s[0]);
            self.pts[0] = region.nearest(x);
            self.len = 2;
            self.direct = false;
        }
        self.push(target, rx_s);
        self.advance(x);
        self.rejoin(f, dt);
        let last = self.len - 1;
        if last < 2 || self.chord_holds(f, dt, last) {
            self.aim_idx = last.max(1);
            self.aimed_rx_s = rx_s;
            return *target;
        }
        // the aim goes on from the vertex it was at (the filter is stopping for it); vertex `lo` is taken as it stands, the ones past it each
        // verified: what is taken is one that held (or the one already aimed at)
        let (mut lo, mut hi) = (self.aim_idx.clamp(1, last - 1), last);
        while hi - lo > 1 {
            let mid = (lo + hi) / 2;
            if self.chord_holds(f, dt, mid) {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        self.aim_idx = lo;
        self.aimed_rx_s = self.rx_s[lo];
        self.pts[lo]
    }

    /// Whether the pose is within `E_MM` of what is certified: the region while it is in force, the chain while the filter is aimed along it. Counts
    /// it if not (and says so on the first tick of a streak).
    pub fn observe(&mut self, pose: &Pose) -> Option<TubeExit> {
        if self.len == 0 {
            return None;
        }
        let x = &self.coords(pose);
        self.advance(x);
        let chain = if self.len == 1 {
            ball_dist_at(x, &self.pts[0], self.rho)
        } else {
            (0..self.len - 1)
                .map(|i| self.off_segment(x, i))
                .fold(f64::INFINITY, f64::min)
        };
        let d = match &self.region {
            Some(region) if self.in_force => chain.min(region.dist(x)),
            _ => chain,
        };
        if d <= E_MM {
            self.outside = false;
            return None;
        }
        self.exits += 1;
        let first = !self.outside;
        self.outside = true;
        if first {
            self.streaks += 1;
        }
        first.then_some(TubeExit {
            pose: *pose,
            dist: d,
        })
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod age_tests;

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    /// Targets aimed at past the chain's room are dropped from its start and counted (#1675): a
    /// stream whose lag stays within CHAIN_CAP targets overflows nothing.
    #[test]
    fn targets_dropped_for_want_of_room_are_counted() {
        let f = PoseFilter::new();
        let mut tube = Tube::new();
        tube.reset(&[0.0; LEGS]);
        for i in 1..=(CHAIN_CAP + 44) as u32 {
            let mut target = [0.0; LEGS];
            target[0] = f64::from(i) * 10.0;
            tube.aim(&f, 1.0 / 800.0, &target, 0.0);
        }
        assert_eq!(
            tube.overflow(),
            45,
            "every target past CHAIN_CAP is counted"
        );
        assert_eq!(tube.exits(), 0, "overflow alone is no excursion");
    }

    /// The branch already taken is let go only for one the filter can take as it moves: each case is refused by one gate alone, and taken at rest.
    #[test]
    fn a_later_branch_is_not_taken_at_a_speed_the_filter_cannot_shed_for_it() {
        let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
        let xyz = |x: f64, y: f64, z: f64| [x, y, z, 0.0, 0.0, 0.0];
        let cases = [
            (
                "one axis cannot stop",
                xyz(90.0, 0.0, 0.0),
                xyz(2.0, 0.0, 0.0),
                xyz(0.4, 0.0, 0.0),
            ),
            (
                "each axis can stop, the budget cannot pay all three",
                xyz(60.0, 60.0, 60.0),
                xyz(2.0, 2.0, 2.0),
                xyz(0.4, 0.4, 0.4),
            ),
            (
                "the speed across the chord leaves the ball",
                xyz(0.0, 40.0, 0.0),
                xyz(0.65, 2.0, 0.0),
                xyz(0.65, 0.22, 0.0),
            ),
        ];
        for (what, v, apex, back) in cases {
            for (v, len) in [(v, 3), ([0.0; LEGS], 2)] {
                let mut f = PoseFilter::with_spacing_window(lo, hi);
                f.reset([0.0; LEGS]);
                f.v = v;
                let mut tube = Tube::new();
                tube.reset(&[0.0; LEGS]);
                tube.push(&apex, 0.0);
                tube.push(&back, 0.0);
                tube.rejoin(&f, 1.0 / 800.0);
                assert_eq!(tube.len, len, "{what}, at {v:?}");
            }
        }
    }

    /// The filter goes straight to the target only if all four hold; each case is refused by one of them alone, and next to one that is taken.
    #[test]
    fn the_filter_goes_straight_only_inside_the_region() {
        const REST: Pose = [0.0; LEGS];
        let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
        let cone = |cap| TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], cap).unwrap();
        let region = cone(20.0);
        // coordinates `off` mm above the cone, rolled by `roll` deg; a roll rate (deg/s), a climb (mm/s: 60 stops in some 0.4 mm)
        let at = |off: f64, roll: f64| [0.0, 0.0, 32.5 + off, roll, 0.0, 0.0];
        let rate = |v: f64| [0.0, 0.0, 0.0, v, 0.0, 0.0];
        let climb = |v: f64| [0.0, 0.0, v, 0.0, 0.0, 0.0];
        let mut tube = Tube::new();
        tube.enter(&region.pose(&at(0.0, 0.0)), Some(region));
        let edge = AIM_MM / region.rho() / DEG; // deg past the cap that are `AIM_MM` from the cone
        let to = at(0.0, 5.0);
        let cases = [
            ("on the cone", true, at(0.0, 0.0), REST, to),
            ("near it", true, at(0.95 * AIM_MM, 0.0), REST, to),
            ("off it", false, at(1.05 * AIM_MM, 0.0), REST, to),
            ("past the cap", false, at(0.0, 20.0 + 1.05 * edge), REST, to),
            (
                "off, stops near",
                false,
                at(1.05 * AIM_MM, 0.0),
                climb(-60.0),
                to,
            ),
            (
                "near, stops off",
                false,
                at(0.8 * AIM_MM, 0.0),
                climb(60.0),
                to,
            ),
            (
                "near, stops nearer",
                true,
                at(0.8 * AIM_MM, 0.0),
                climb(-60.0),
                to,
            ),
            ("target on", true, to, REST, at(0.9 * SAME_MM, 0.0)),
            ("target off", false, to, REST, at(1.1 * SAME_MM, 0.0)),
            ("target past the cap", false, to, REST, at(0.0, 20.1)),
            ("stops inside", true, at(0.0, 19.9), rate(-60.0), to),
            ("stops outside", false, at(0.0, 19.9), rate(60.0), to),
            ("no stop known", false, at(0.0, 0.0), rate(-5000.0), to),
        ];
        let dt = 1.0 / 800.0;
        for (what, straight, x, v, target) in cases {
            let mut f = PoseFilter::with_spacing_window(lo, hi);
            f.reset(x);
            f.v = v;
            let aim = tube.in_region(&f, dt, &target);
            assert_eq!(aim == Some(target), straight, "{what}: {aim:?}");
        }
        let mut f = PoseFilter::with_spacing_window(lo, hi);
        f.reset(at(0.0, 0.0));
        for (what, said) in [("none", None), ("another cone", Some(cone(10.0)))] {
            tube.certify(said);
            assert!(tube.in_region(&f, dt, &to).is_none(), "in force: {what}");
        }
    }

    /// Along the cap toward a target a quarter round it: the filter speeds up as long as the brake after its next step ends in the region, then brakes to
    /// where it still can, and has no way in the region at a speed it cannot shed there.
    #[test]
    fn a_step_after_which_the_brake_would_leave_the_region_is_not_taken() {
        let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
        let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
        let at = |roll: f64, pitch: f64| [0.0, 0.0, 32.5, roll, pitch, 0.0];
        let (dt, target) = (1.0 / 800.0, at(0.0, 20.0));
        let mut tube = Tube::new();
        tube.enter(&region.pose(&at(20.0, 0.0)), Some(region));
        let mut seen = Vec::new();
        for rate in 0..200 {
            let mut f = PoseFilter::with_spacing_window(lo, hi);
            f.reset(at(20.0, 0.0));
            f.v[4] = f64::from(rate);
            let brakes_to = stops_at(&f, dt, |x| region.dist(x) <= AIM_MM);
            let way = match tube.in_region(&f, dt, &target) {
                Some(aim) if aim == target => "to the target",
                Some(aim) => {
                    assert_eq!(Some(aim), brakes_to, "{rate} deg/s");
                    "brakes"
                }
                None => {
                    assert_eq!(brakes_to, None, "{rate} deg/s");
                    "none"
                }
            };
            if seen.last() != Some(&way) {
                seen.push(way);
            }
        }
        assert_eq!(seen, ["to the target", "brakes", "none"]);
    }

    /// `stops_at` is where the brake ends, at the greatest rate a chord of the cone gives (195 deg/s: 42 deg at 900 deg/s^2) and the closest spacing.
    #[test]
    fn the_stop_is_followed_to_its_end() {
        let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
        for (rate, dt) in [(60.0, 1.0 / 800.0), (195.0, 1.0 / 800.0), (195.0, lo)] {
            let mut f = PoseFilter::with_spacing_window(lo, hi);
            f.v[3] = rate;
            let said = stops_at(&f, dt, |_| true);
            let mut ticks = 0;
            while !f.brake(dt).1 {
                ticks += 1;
                assert!(ticks < 5000, "the brake does not end");
            }
            assert_eq!(said, Some(f.x), "{rate} deg/s: {ticks} ticks at {dt} s");
        }
    }

    /// Where the filter leaves the region off the cone, the chain goes on from the cone, not from where the filter stands (the distance it already has from
    /// the cone is not given twice), and by way of the last target taken there: only from that one is the next target certified.
    #[test]
    fn the_chain_out_of_the_region_starts_on_the_cone() {
        let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
        let at = |mm: f64, roll: f64| region.pose(&[0.0, 0.0, 32.5 + mm, roll, 0.0, 0.0]);
        let mut tube = Tube::new();
        tube.enter(&at(0.0, 0.0), Some(region));
        let mut f = PoseFilter::new();
        f.reset(tube.coords(&at(0.6, 0.0)));
        let (dt, target) = (1.0 / 800.0, at(0.0, 3.0));
        assert_eq!(tube.aim(&f, dt, &target, 0.0), tube.coords(&target));
        let mut nudged = target;
        nudged[0] += 6.0;
        tube.aim(&f, dt, &nudged, 0.0);
        tube.certify(None);
        let mut there = tube.clone();
        assert!(
            there.observe(&target).is_none(),
            "the last target taken is on the way"
        );
        assert!(tube.observe(&at(0.6, 0.0)).is_none());
        assert!(tube.observe(&at(1.1 * E_MM, 0.0)).is_some());
    }
}
