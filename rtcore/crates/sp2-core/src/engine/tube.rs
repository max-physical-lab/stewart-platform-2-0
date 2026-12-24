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

use crate::LEGS;
use crate::kin::rot::{DEG, rpy_matrix};
use crate::tag_grid::FILTER_DT_MAX_S;

use super::modes::{BUDGET_EQUALITY, PoseFilter};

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

type Pose = [f64; LEGS];

/// The ball metric between two poses: `|d xyz| + RHO angle(R_a, R_b)`.
pub fn ball_dist(a: &Pose, b: &Pose) -> f64 {
    let dc = ((a[0] - b[0]).powi(2) + (a[1] - b[1]).powi(2) + (a[2] - b[2]).powi(2)).sqrt();
    let ra = rpy_matrix(a[3], a[4], a[5]);
    let rb = rpy_matrix(b[3], b[4], b[5]);
    // trace(Ra^T Rb) = sum of the elementwise products
    let tr: f64 = (0..9).map(|i| ra[i] * rb[i]).sum();
    let ang = ((tr - 1.0) * 0.5).clamp(-1.0, 1.0).acos();
    dc + RHO_MM_RAD * ang
}

fn scale() -> [f64; LEGS] {
    let k = RHO_MM_RAD * DEG;
    [1.0, 1.0, 1.0, k, k, k]
}

/// The distance (ball metric) of `x` from the segment `a`-`b` (poses interpolated linearly, as the host's chord is): at the point of the segment
/// nearest in the scaled coordinates, so an upper bound of the least distance (equal to first order, and the error of it is second order in the angles).
pub fn dist_to_segment(x: &Pose, a: &Pose, b: &Pose) -> f64 {
    let k = scale();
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
    ball_dist(x, &q)
}

/// Whether the filter can still stop at `tgt` on a step of `dt`: every axis on its own (`PoseFilter::stop`), and all of them together within the
/// crank-acceleration budget they share. Each axis alone is held to `STREAM_A_MAX`, so three that each just stop owe more than the budget pays.
fn can_stop_at(f: &PoseFilter, tgt: &Pose, dt: f64) -> bool {
    let dt = dt.min(FILTER_DT_MAX_S);
    let dt_min = f.dt_min(dt);
    let stops: [(f64, bool); LEGS] = std::array::from_fn(|i| f.stop(i, tgt[i], dt_min));
    stops.iter().all(|s| s.1)
        && f.crank_accel_est(&stops.map(|s| s.0))
            <= f.budget(dt, f.dt_prev) * (1.0 + BUDGET_EQUALITY)
}

/// A tick on which the filter stood outside the tube (`Tube::observe`): where, and how far from the chain (mm, ball metric).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TubeExit {
    pub pose: Pose,
    pub dist: f64,
}

/// The chain of targets and what is counted on it.
#[derive(Debug, Clone)]
pub struct Tube {
    pts: [Pose; CHAIN_CAP],
    /// When each vertex was received (s, the clock of `aim`'s `rx_s`): a target sent again at the same place is the newer one.
    rx_s: [f64; CHAIN_CAP],
    len: usize,
    /// The vertex the filter was aimed at on the last tick: the aim never falls back behind it (a stop planned for it cannot be unplanned).
    aim_idx: usize,
    /// When the vertex `aim` last returned was received: kept beside `aim_idx`, which moves on when the chain behind the filter is cut.
    aimed_rx_s: f64,
    aim_mm: f64,
    margin: f64,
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
            exits: 0,
            streaks: 0,
            overflow: 0,
            outside: false,
        }
    }

    /// The stream starts, or restarts, at `x`: the chain is that pose alone (the last certified pose, which the first target is certified from).
    pub fn reset(&mut self, x: &Pose) {
        self.pts[0] = *x;
        self.len = 1;
        self.aim_idx = 1;
        self.aimed_rx_s = f64::NAN;
        self.outside = false;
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
    /// received, so it grows both when the aim falls behind on the chain and when no newer target comes. NaN before a target is aimed at.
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
        if self.len >= 2 && ball_dist(target, &self.pts[self.len - 2]) < SAME_MM {
            self.pts[self.len - 1] = *target;
            return;
        }
        if ball_dist(target, &self.pts[self.len - 1]) < SAME_MM {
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

    /// The segment the filter is on: the nearest to `x`, from the one it was on forward; the chain before it is dropped.
    fn advance(&mut self, x: &Pose) {
        if self.len < 2 {
            return;
        }
        let mut s = 0;
        let mut d = dist_to_segment(x, &self.pts[0], &self.pts[1]);
        while s + 2 < self.len {
            let n = dist_to_segment(x, &self.pts[s + 1], &self.pts[s + 2]);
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
            dist_to_segment(&f.x, &self.pts[s], &self.pts[s + 1]) <= self.aim_mm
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
            && (1..j).all(|i| dist_to_segment(&self.pts[i], &f.x, &self.pts[j]) <= self.aim_mm)
    }

    /// Whether the filter can turn onto the chord to vertex `j` inside the tube: the speed across the chord (in the scaled space of the ball metric,
    /// where angles count `RHO` per radian) goes on moving the pose off the chord for at most `PoseFilter::traverse_time`, so the distance it adds is
    /// at most `v_across * traverse_time`, which must stay within what the chord leaves of the ball, `E_MM - aim_mm`. A speed along the chord (a
    /// straight stream) turns nothing.
    fn turn_ok(&self, f: &PoseFilter, dt: f64, j: usize) -> bool {
        let k = scale();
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

    /// The pose the filter is aimed at on this tick: `target` (the latest) if the chord to it holds, else the farthest vertex that does.
    /// `rx_s` is when `target` was received (s), what `aim_age_s` counts from.
    pub fn aim(&mut self, f: &PoseFilter, dt: f64, target: &Pose, rx_s: f64) -> Pose {
        let x = &f.x;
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

    /// Whether `x` is within `E_MM` of the chain; counts it if not (and says so on the first tick of a streak).
    pub fn observe(&mut self, x: &Pose) -> Option<TubeExit> {
        if self.len == 0 {
            return None;
        }
        self.advance(x);
        let d = if self.len == 1 {
            ball_dist(x, &self.pts[0])
        } else {
            (0..self.len - 1)
                .map(|i| dist_to_segment(x, &self.pts[i], &self.pts[i + 1]))
                .fold(f64::INFINITY, f64::min)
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
        first.then_some(TubeExit { pose: *x, dist: d })
    }
}

#[cfg(test)]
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

    /// The age by hand, from the times handed in. Aimed at the latest target it is that target's own age. A filter at rest before a right-angle
    /// corner cannot be aimed past it (the chord would cut it), so its age goes on from when the corner was received. The age stays with its vertex
    /// when the chain is cut behind the filter and when the oldest targets are dropped for want of room.
    #[test]
    fn the_age_of_the_aim_counts_from_when_its_vertex_was_received() {
        const DT: f64 = 1.0 / 800.0;
        let xy = |x: f64, y: f64| [x, y, 0.0, 0.0, 0.0, 0.0];
        let near = |a: f64, b: f64| (a - b).abs() < 1e-9;
        let mut f = PoseFilter::new();
        f.reset(xy(0.0, 0.0));
        let mut tube = Tube::new();
        assert!(tube.aim_age_s(5.0).is_nan(), "no chain");
        tube.reset(&f.x);
        assert!(tube.aim_age_s(5.0).is_nan(), "no target yet");

        let (a, b, c) = (xy(20.0, 0.0), xy(20.0, 20.0), xy(0.0, 20.0));
        assert_eq!(tube.aim(&f, DT, &a, 10.0), a);
        assert!(near(tube.aim_age_s(10.4), 0.4), "no newer target came");
        assert_eq!(tube.aim(&f, DT, &a, 11.0), a);
        assert!(
            near(tube.aim_age_s(11.0), 0.0),
            "the same place, sent again"
        );
        for t in [11.25, 12.0] {
            assert_eq!(tube.aim(&f, DT, &b, t), a);
            assert!(near(tube.aim_age_s(t), t - 11.0), "aimed at a, at {t}");
        }
        f.reset(xy(20.0, 10.0));
        assert_eq!(tube.aim(&f, DT, &c, 13.0), b, "past a, before b");
        assert!(near(tube.aim_age_s(13.5), 1.5), "aimed at b");
        assert_eq!(tube.observe(&xy(10.0, 20.0)), None, "on the way to c");
        assert!(near(tube.aim_age_s(13.5), 1.5), "b is cut, the aim was b");

        f.reset(xy(0.0, 0.0));
        tube.reset(&f.x);
        assert!(tube.aim_age_s(14.0).is_nan(), "the chain starts over");
        let up = |k: usize| xy(20.0, 10.0 * k as f64);
        let mut aimed = f.x;
        for k in 0..CHAIN_CAP + 10 {
            aimed = tube.aim(&f, DT, &up(k), k as f64);
        }
        let dropped = tube.overflow() as usize;
        assert_eq!(dropped, 11, "the start and the targets 0 to 9");
        assert_eq!(aimed, up(dropped));
        assert!(near(tube.aim_age_s(300.0), 300.0 - dropped as f64));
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
}
