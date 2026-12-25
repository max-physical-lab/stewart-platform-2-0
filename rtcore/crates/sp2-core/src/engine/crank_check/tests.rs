#![allow(clippy::unwrap_used, clippy::expect_used)]

use super::*;
use crate::tag_grid::{V_G, filter_spacing_window};

const DT: f64 = 1.0 / 800.0;
/// Crank gains of a cone (deg per mm, deg per deg).
const CONE: [f64; LEGS] = [0.41, 0.53, 0.67, 2.9, 2.3, 1.3];
const ROLL: usize = 3;

/// Cranks that turn `gains` for each unit of an axis, the same everywhere; no pose with a roll past `wall` (deg) is reached. `free`: in a region, the poses
/// with x 0.
struct Straight {
    gains: [f64; LEGS],
    wall: f64,
    free: bool,
}

impl CrankMap for Straight {
    fn cranks(&self, pose: &[f64; LEGS]) -> Option<[f64; LEGS]> {
        let turned: f64 = self.gains.iter().zip(pose).map(|(g, x)| g * x).sum();
        (pose[ROLL] <= self.wall).then_some([turned.to_radians(); LEGS])
    }

    fn off_region(&self, pose: &[f64; LEGS]) -> Option<f64> {
        self.free.then(|| pose[0].abs())
    }
}

/// The cranks a cone of `CONE` gives, `steep` times over.
fn cranks(steep: f64) -> Straight {
    Straight {
        gains: CONE.map(|g| steep * g),
        wall: f64::INFINITY,
        free: false,
    }
}

/// The engine's filter at 800 Hz on a stream of the cone `CONE`, at rest at the origin.
fn following() -> PoseFilter {
    let (least, greatest) = filter_spacing_window(800.0);
    let mut f = PoseFilter::with_spacing_window(least, greatest);
    f.follow_with(Some(CONE));
    f
}

fn roll(deg: f64) -> [f64; LEGS] {
    let mut pose = [0.0; LEGS];
    pose[ROLL] = deg;
    pose
}

/// A way in the cone uses all the cranks are held to and no more: they speed up at `A_G` as the board reads it, and go on at `V_G`, at every spacing.
#[test]
fn the_cranks_get_the_whole_budget_and_the_whole_speed() {
    let map = cranks(1.0);
    for dt in [DT, 5.0 * DT, FILTER_DT_MAX_S] {
        for way in [1.0, -1.0] {
            let mut f = following();
            let (mut fastest, mut read) = (0.0f64, 0.0f64);
            let (mut x, mut v) = (0.0, 0.0);
            for _ in 0..(1.0 / dt) as usize {
                let to = CONE[ROLL] * f.step_with(&roll(way * 200.0), dt, &map)[ROLL];
                let now = (to - x) / dt;
                read = read.max((now - v).abs() / dt);
                (x, v) = (to, now);
                fastest = fastest.max(CONE[ROLL] * f.v[ROLL].abs());
            }
            assert_eq!(f.crank_shortfalls(), 0);
            let of = fastest / V_G;
            assert!((0.98..=1.0 + 1e-9).contains(&of), "{dt} s: {of} of V_G");
            let of = read / A_G;
            assert!(of <= 1.0 + 1e-9, "{dt} s: {of} of A_G");
            assert!(dt > DT || of > 0.99, "{dt} s: only {of} of A_G");
        }
    }
}

/// A target that moves at nearly `V_G` is kept up with, also in the longest frame, late after regular ones: it turns the cranks further than any other,
/// and is not cut for it.
#[test]
fn a_late_frame_at_nearly_the_whole_speed_is_not_cut() {
    let (map, v) = (cranks(1.0), 0.97 * V_G / CONE[ROLL]);
    for late in [DT, 5.0 * DT, FILTER_DT_MAX_S] {
        let mut f = following();
        for k in 1..=800 {
            f.step_with(&roll(v * DT * f64::from(k)), DT, &map);
        }
        let from = f.x[ROLL];
        let x = f.step_with(&roll(v * (1.0 + late)), late, &map)[ROLL];
        let went = (x - from) / late;
        assert!((went / v - 1.0).abs() < 0.02, "{late} s: {went} of {v}");
    }
}

/// Where going on for the longest frame would take the plate out of the reach, it is too fast, however short a way its target asks.
#[test]
fn a_step_never_ends_at_a_speed_that_leaves_the_reach_in_the_longest_frame() {
    let map = Straight {
        gains: CONE,
        wall: 3.0,
        free: false,
    };
    let mut f = following();
    let mut nearest = f64::INFINITY;
    for k in 0..800 {
        f.step_with(&roll(2.9), DT, &map);
        let ahead = f.x[ROLL] + f.v[ROLL] * FILTER_DT_MAX_S;
        assert!(ahead <= map.wall + 1e-9, "tick {k}: {ahead} deg ahead");
        nearest = nearest.min(map.wall - ahead);
    }
    assert!(
        nearest < 0.1,
        "the wall was never what held it: {nearest} deg"
    );
    assert!((f.x[ROLL] - 2.9).abs() < 1e-3, "it arrives: {}", f.x[ROLL]);
}

/// With no stop the board would read within the budget (a filter in motion whose cranks were at rest), the step taken is the one that asks least and still
/// ends at the target, and it is counted.
#[test]
fn with_no_stop_within_the_budget_the_gentlest_one_is_taken() {
    let v = 20.0;
    for way in [1.0, -1.0] {
        let mut f = following();
        f.v[ROLL] = way * v;
        let to = 0.5;
        f.step_with(&roll(way * to), DT, &cranks(1.0));
        assert_eq!(f.crank_shortfalls(), 1);
        let after = v - v * v / (2.0 * to) * DT;
        let x = 0.5 * (v + after) * DT;
        assert!((way * f.v[ROLL] - after).abs() < 1e-6, "{:?}", f.v);
        assert!((way * f.x[ROLL] - x).abs() < 1e-9, "{:?}", f.x);
    }
}

/// The tick after a stop that ended inside a step reads what was left of the motion: held to the budget too, and no harder. On cranks steeper than the
/// gains say, for there the check is what holds a stop.
#[test]
fn the_tick_after_a_stop_reads_within_the_budget() {
    let mut most = 0.0f64;
    for (steep, first) in (10..=40).flat_map(|k| (0..8).map(move |n| (0.1 * f64::from(k), n))) {
        for ticks in 0..=12 {
            let map = cranks(steep);
            let mut f = following();
            // (a first tick of another spacing, for speeds between those of whole ticks)
            f.step_with(&roll(50.0), DT * (0.55 + 0.05 * f64::from(first)), &map);
            for _ in 0..ticks {
                f.step_with(&roll(50.0), DT, &map);
            }
            let mut left = 0.0;
            for _ in 0..PLAN_STEPS {
                let from = f.x[ROLL];
                let (x, stopped) = f.brake_with(DT, &map);
                left = steep * CONE[ROLL] * (x[ROLL] - from) / DT;
                if stopped {
                    break;
                }
            }
            assert_eq!((f.crank_shortfalls(), f.v[ROLL]), (0, 0.0));
            most = most.max(left / DT);
        }
    }
    let of = most / A_G;
    assert!((0.97..=1.0 + 1e-9).contains(&of), "{of} of A_G");
}

/// A filter that stands farther off its region than it may go comes back, and never farther out, also from a speed that takes it out.
#[test]
fn a_filter_off_its_region_comes_back() {
    let map = Straight {
        free: true,
        ..cranks(1.0)
    };
    for speed in [0.0, 60.0, -60.0] {
        let mut f = following();
        f.x[0] = 2.0 * AIM_MM;
        f.v[0] = speed;
        let most = f.off_region(&map).unwrap();
        for _ in 0..800 {
            f.step_with(&[0.0; LEGS], DT, &map);
            assert!(f.x[0].abs() <= most + 1e-9, "{} of {most} mm", f.x[0]);
        }
        assert!(f.x[0].abs() < 1e-3, "from {speed} mm/s: {} mm", f.x[0]);
    }
}

/// A filter in motion at `v` from `x`, and the cranks with it, as `map` turns them.
fn in_motion(x: [f64; LEGS], v: [f64; LEGS], map: &Straight) -> PoseFilter {
    let mut f = following();
    (f.x, f.v) = (x, v);
    f.hist = Some(Hist {
        q_deg: degrees(map.cranks(&x).unwrap()),
        v_deg_s: degrees(map.cranks(&v).unwrap()),
        dt: DT,
    });
    f
}

/// A filter seated at another pose goes on as a new one there: the cranks it read before are not of that pose.
#[test]
fn a_filter_seated_anew_starts_from_rest_there() {
    let map = cranks(1.0);
    let mut f = following();
    for _ in 0..40 {
        f.step_with(&roll(9.0), DT, &map);
    }
    assert!(f.is_moving(), "premise: seated anew in motion");
    let mut new = following();
    for filter in [&mut f, &mut new] {
        filter.reset(roll(-5.0));
    }
    for tick in 0..200 {
        let now = [&mut f, &mut new].map(|filter| filter.step_with(&roll(-2.0), DT, &map));
        assert_eq!(now[0], now[1], "tick {tick}");
    }
    assert_eq!(f.crank_shortfalls() + f.crank_unverified(), 0);
}

/// In a region the step taken when no stop is verified is the straight stop's too, toward a target or braking: it ends where that one would have. (No stop
/// holds from cranks at rest under a filter in motion, nor on cranks steeper than the gains say.)
#[test]
fn with_no_stop_within_the_budget_the_straight_one_is_taken_in_a_region() {
    let v = [0.0, 0.0, 0.0, 20.0, 14.0, 0.0];
    let map = |steep| Straight {
        free: true,
        ..cranks(steep)
    };
    let mut from_rest = following();
    from_rest.v = v;
    let steep = in_motion([0.0; LEGS], v, &map(1.2));
    let far = [0.0, 0.0, 0.0, 50.0, 50.0, 0.0];
    for (map, from, to) in [
        (map(1.0), from_rest, Some(roll(0.5))),
        (map(1.0), from_rest, None),
        (map(1.2), steep, Some(far)),
        (map(1.2), steep, None),
    ] {
        let mut f = from;
        if let Some(to) = to {
            f.step_with(&to, DT, &map);
        } else {
            f.brake_with(DT, &map);
        }
        let counted = f.crank_shortfalls() + f.crank_unverified();
        assert_eq!(counted, 1, "{to:?}");
        for (now, end) in f.straight_stop().iter().zip(from.straight_stop()) {
            assert!((now - end).abs() < 1e-9, "{to:?}: {now} of {end}");
        }
    }
}

/// A filter that comes into a region stops in it, not where it had planned to before: there the roll stopped first and the way off the region went on.
#[test]
fn the_plan_from_before_a_region_is_not_followed_in_it() {
    let map = Straight {
        free: true,
        ..cranks(1.0)
    };
    let at = |mm: f64, deg: f64| [mm, 0.0, 0.0, deg, 0.0, 0.0];
    let mut f = in_motion(at(0.15, 0.0), at(70.0, 15.0), &map);
    (f.plan_tgt, f.plan_dt) = (Some(at(5.0, 0.078)), DT);
    for _ in 0..200 {
        f.step_with(&at(9.0, 9.0), DT, &map);
        assert!(f.x[0] <= AIM_MM + 1e-9, "{} mm off", f.x[0]);
    }
}

/// In a region a step is taken only with the straight stop after it verified, and that is the plan it leaves: no target that jumps leaves the filter
/// without one, at spacings that change where the gains are the cranks' own, and at one where the cranks turn more than they say.
#[test]
fn the_stop_a_step_in_a_region_leaves_is_the_straight_one() {
    let changing = [1.0, 0.5, 20.0, 0.6, 3.0, 0.5, 7.0].as_slice();
    for (steep, spacings) in [(1.0, changing), (1.02, &[1.0]), (1.2, &[1.0])] {
        let map = Straight {
            free: true,
            ..cranks(steep)
        };
        let mut f = following();
        for (k, of) in (0..1600).zip(spacings.iter().cycle()) {
            let way = if k / 40 % 2 == 0 { 1.0 } else { -1.0 };
            let mut to = roll(way * 12.0);
            to[4] = if k / 56 % 2 == 0 { 9.0 } else { -9.0 };
            f.step_with(&to, of * DT, &map);
            assert_eq!(f.plan_tgt, Some(f.straight_stop()), "{steep}: tick {k}");
        }
        let counts = (f.crank_shortfalls(), f.crank_unverified());
        assert_eq!(counts, (0, 0), "{steep}");
    }
}

/// `crank_limited` counts each step the check had to cut back, and `crank_work_max` the most solves any one step made: a step cut back
/// (the gentlest-stop scenario) counts once, the same step again counts again, and a still step counts neither (#2015).
#[test]
fn crank_limited_counts_each_cut_step_and_work_max_counts_the_most_solves() {
    let mut still = following();
    still.step_with(&[0.0; LEGS], DT, &cranks(1.0));
    assert_eq!(still.crank_limited(), 0);
    for way in [1.0, -1.0] {
        let mut f = following();
        for want in [1, 2] {
            f.x = [0.0; LEGS];
            f.v = [0.0; LEGS];
            f.v[ROLL] = way * 20.0;
            f.hist = None;
            f.plan_tgt = None;
            f.step_with(&roll(way * 0.5), DT, &cranks(1.0));
            assert_eq!(f.crank_limited(), want, "way {way}");
            assert_eq!(f.crank_shortfalls(), want, "way {way}");
        }
        assert!(
            f.crank_work_max() > still.crank_work_max(),
            "cut steps {} of still {}",
            f.crank_work_max(),
            still.crank_work_max()
        );
    }
}

/// A brake that keeps no plan takes the hardest step that reads at most `A_G`, whether the stop after it could be verified or not: over many
/// steepnesses and speeds no step reads more. Both kinds are seen where the hardest step reads just over it, so a budget 10 % larger would take it (#2015).
#[test]
fn a_brake_without_a_plan_takes_no_step_over_a_g() {
    let from = roll(10.0);
    let (mut verified, mut unverified) = (0, 0);
    for (speed, end) in [
        (-0.3, 10.0),
        (-1.0, 10.0),
        (-3.0, 10.0),
        (-30.0, 0.0),
        (-90.0, 0.0),
    ] {
        for k in 1..=2000u32 {
            let map = cranks(0.01 * f64::from(k));
            let turned = |pose: &[f64; LEGS]| degrees(map.cranks(pose).unwrap());
            let (q0, v0) = (turned(&from), turned(&roll(speed)));
            let read = |to: &[f64; LEGS]| {
                let q = turned(to);
                let dq: [f64; LEGS] = std::array::from_fn(|i| q[i] - q0[i]);
                guard_reading(&dq, DT, &v0, DT)
                    .into_iter()
                    .fold(0.0, f64::max)
            };
            let mut f = in_motion(from, roll(speed), &map);
            f.tgt = roll(end);
            f.plan_tgt = Some(roll(end));
            let hardest = read(&{ f }.brake_scaled(DT, 1.0).0);
            let (to, _) = f.brake_with(DT, &map);
            if f.crank_shortfalls() > 0 {
                continue; // no step at all reads within it: counted, and asked elsewhere
            }
            let taken = read(&to);
            assert!(
                taken <= A_G * (1.0 + 1e-9),
                "{speed} deg/s, cranks x{}: {taken}",
                0.01 * f64::from(k)
            );
            if hardest > A_G * 1.001 && hardest < A_G * 1.1 {
                *(if f.crank_unverified() > 0 {
                    &mut unverified
                } else {
                    &mut verified
                }) += 1;
            }
        }
    }
    assert!(
        verified > 0 && unverified > 0,
        "premise: {verified} verified, {unverified} not"
    );
}
