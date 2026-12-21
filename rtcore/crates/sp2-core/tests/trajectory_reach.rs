//! A compiled trajectory is refused at load when one of its poses is outside the crank model's reach (max-physical-lab/stewart-platform-2-0#1496):
//! the trajectory mode sends the reach's poses as they are, with no pose filter in between, so an unreachable one stops the cranks in one tick.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use sp2_core::LEGS;
use sp2_core::kin::ZERO_POSE;

mod common;
use common::symmetric_ik;

const FAR: [f64; LEGS] = [0.0, 0.0, 500.0, 0.0, 0.0, 0.0];

#[test]
fn the_far_pose_is_outside_the_toy_rig_reach() {
    let ik = symmetric_ik();
    assert!(ik.reach(&FAR, None, None).1.iter().any(|&b| !b));
    assert!(ik.reach(&ZERO_POSE, None, None).1.iter().all(|&b| b));
}

#[test]
fn the_first_unreachable_sample_is_named() {
    let ik = symmetric_ik();
    let mut poses = vec![ZERO_POSE; 10];
    poses[4] = FAR;
    poses[7] = FAR;
    assert_eq!(ik.first_unreachable(&poses), Some(4));
}

#[test]
fn an_unreachable_last_sample_is_named() {
    let ik = symmetric_ik();
    let mut poses = vec![ZERO_POSE; 10];
    poses[9] = FAR;
    assert_eq!(ik.first_unreachable(&poses), Some(9));
}

#[test]
fn a_reachable_trajectory_is_not_refused() {
    let ik = symmetric_ik();
    let poses = vec![ZERO_POSE; 10];
    assert_eq!(ik.first_unreachable(&poses), None);
}

#[test]
fn a_non_finite_sample_is_left_to_the_store_to_refuse() {
    let ik = symmetric_ik();
    let mut poses = vec![ZERO_POSE; 4];
    poses[2] = [f64::NAN; LEGS];
    assert_eq!(ik.first_unreachable(&poses), None);
}
