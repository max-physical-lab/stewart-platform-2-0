//! The filter's brake as the tube reads it: whether stops are payable together, whether one stays inside, and the chain after one.
#![allow(clippy::unwrap_used)]

use super::*;

/// The chain out of the region goes by way of the last target taken there also where the filter was not aimed at it but at the end of its own brake: the
/// next target is certified from that target, not from there.
#[test]
fn the_chain_out_of_a_brake_in_the_region_goes_by_the_target() {
    let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
    let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
    let at = |roll: f64, pitch: f64| region.pose(&[0.0, 0.0, 32.5, roll, pitch, 0.0]);
    let (dt, target) = (1.0 / 800.0, at(0.0, 20.0));
    let mut tube = Tube::new();
    tube.enter(&at(20.0, 0.0), Some(region));
    let mut f = PoseFilter::with_spacing_window(lo, hi);
    f.reset(tube.coords(&at(20.0, 0.0)));
    let brakes = (0..200).any(|rate| {
        f.v[4] = f64::from(rate);
        tube.in_region(&f, dt, &tube.coords(&target))
            .is_some_and(|aim| aim != tube.coords(&target))
    });
    assert!(brakes, "premise: at some speed it is aimed at its brake");
    tube.aim(&f, dt, &target);
    let mut nudged = target;
    nudged[0] += 6.0;
    tube.aim(&f, dt, &nudged);
    tube.certify(None);
    assert!(tube.observe(&target).is_none());
}

/// A stop by a pose that is not inside is none, wherever on its way that pose is: in the middle, or where it rests.
#[test]
fn a_stop_by_a_pose_that_is_not_inside_is_none() {
    let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
    let mut f = PoseFilter::with_spacing_window(lo, hi);
    f.v[3] = 60.0;
    let dt = 1.0 / 800.0;
    let rest = stops_at(&f, dt, |_| true).unwrap()[3];
    let middle = |x: &Pose| (0.4 * rest..0.6 * rest).contains(&x[3]);
    assert_eq!(stops_at(&f, dt, |x| !middle(x)), None);
    assert_eq!(stops_at(&f, dt, |x| x[3] != rest), None);
}

/// Two stops can be made together when what they owe of the cranks is within the budget, to rounding, though each could be made alone.
#[test]
fn stops_are_payable_together_up_to_the_budget() {
    let gains = [0.41, 0.53, 0.67, 2.9, 2.3, 1.3];
    for said in [None, Some(gains)] {
        let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
        let mut f = PoseFilter::with_spacing_window(lo, hi);
        f.follow_with(said);
        let payable = [
            (0.95, true),
            (1.0 + 0.5 * BUDGET_EQUALITY, true),
            (1.05, false),
        ];
        for (share, payable) in payable {
            let mut to = [0.0; LEGS];
            for axis in [3, 4] {
                let mut unit = [0.0; LEGS];
                unit[axis] = 1.0;
                let a = 0.5 * share * f.budget / f.crank_accel_est(&unit);
                f.v[axis] = 30.0;
                to[axis] = 30.0 * 30.0 / (2.0 * a) - 1e-10;
            }
            assert_eq!(can_stop_at(&f, &to, 1.0 / 800.0), payable, "{share}");
        }
    }
}
