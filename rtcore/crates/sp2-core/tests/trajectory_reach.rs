//! Refusal of a compiled trajectory whose motion leaves the crank model's reach (max-physical-lab/stewart-platform-2-0#1496).
//!
//! The trajectory mode sends the pose `TrajectoryStore::eval` gives at each tick, with no pose filter in between, so an unreachable pose
//! stops the cranks in one tick. Checking the samples is not enough: the not-a-knot spline through reachable samples can leave reach between
//! two of them, and the tick grid is what the engine plays.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::engine::{TrajectoryStore, spline_curvature};

mod common;
use common::symmetric_ik;

const FAR: [f64; AXES] = [0.0, 0.0, 500.0, 0.0, 0.0, 0.0];
const RATE_HZ: f64 = 800.0;
const DT: f64 = 0.02;

/// The highest z (mm, zero tilt) the rig reaches, to 0.5 mm.
fn reach_edge_z(ik: &sp2_core::machine::stewart::kin::CrankIK) -> f64 {
    let at = |z: f64| [0.0, 0.0, z, 0.0, 0.0, 0.0];
    let mut z = 0.0;
    while ik.first_unreachable(&[at(z + 0.5)]).is_none() {
        z += 0.5;
        assert!(z < 1000.0, "the rig never leaves reach");
    }
    z
}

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
    poses[2] = [f64::NAN; AXES];
    assert_eq!(ik.first_unreachable(&poses), None);
}

#[test]
fn a_spline_that_leaves_reach_between_reachable_samples_is_refused() {
    let ik = symmetric_ik();
    let top = [0.0, 0.0, reach_edge_z(&ik), 0.0, 0.0, 0.0];
    let mut samples = vec![ZERO_POSE, ZERO_POSE];
    samples.extend([top; 3]);
    samples.extend([ZERO_POSE, ZERO_POSE]);
    assert_eq!(
        ik.first_unreachable(&samples),
        None,
        "precondition: every sample is reachable"
    );
    let mut store = TrajectoryStore::with_capacity(samples.len());
    assert!(store.load(1, DT, &samples, &spline_curvature(&samples)));
    let (t, near) = store
        .first_unreachable_tick(&ik, RATE_HZ, 0..store.ticks(RATE_HZ))
        .expect("the spline leaves reach between the samples");
    assert_eq!(near, (t / DT).round() as usize, "the nearest sample");
    assert!(t > 0.0 && t < DT * (samples.len() - 1) as f64);
}

#[test]
fn a_spline_that_stays_in_reach_is_not_refused() {
    let ik = symmetric_ik();
    let samples = vec![ZERO_POSE; 12];
    let mut store = TrajectoryStore::with_capacity(samples.len());
    assert!(store.load(1, DT, &samples, &spline_curvature(&samples)));
    assert_eq!(
        store.first_unreachable_tick(&ik, RATE_HZ, 0..store.ticks(RATE_HZ)),
        None
    );
}
