#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use super::*;
use crate::protocol::{RtAction, RtEvent};
use crate::rig::symmetric_ik;
use crate::rt_loop::StagedTrajectory;
use crate::rt_loop::tests::{Bench, DT, status};
use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, ControlMode, EngineCmd};
use sp2_core::kin::ZERO_POSE;
use sp2_core::wire::BoardState;

fn reply_code(replies: &[RtEvent], id: u64) -> Option<(bool, &'static str)> {
    replies.iter().find_map(|event| match event {
        RtEvent::CmdReply { id: got, ok, code } if *got == id => Some((*ok, *code)),
        _ => None,
    })
}

fn bench_on_zero() -> (Bench, f64, [f64; LEGS]) {
    let ik = symmetric_ik();
    let q = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 4096));
    let mut t = 0.0;
    bench.bring_on(q, &mut t);
    (bench, t, q)
}

/// A finished crank brake ends in `CrankHold`, which counts as a Hold everywhere a Hold
/// is required (`modes.rs`): a recovery start from it at rest must be accepted, not
/// refused until a power cycle reseats the mode.
#[test]
fn start_recovery_from_crank_hold_at_rest_is_accepted() {
    let (mut bench, mut t, q) = bench_on_zero();
    bench.load_plan(41, true);
    t += DT;
    bench.tick(t, Some(status(4, BoardState::On, t, q)));
    bench.engine.mode = ControlMode::CrankHold { q };
    assert!(
        bench.engine.commanded_at_rest(),
        "premise: the held cranks must be at rest"
    );
    assert!(
        bench.engine.trajectory_starts_at_command(),
        "premise: the recovery plan must start at the held cranks"
    );
    bench.action(
        51,
        RtAction::StartRecovery {
            traj_id: 41,
            expires_at: t + 0.1,
        },
    );
    t += DT;
    bench.tick_at(t, t, Some(status(5, BoardState::On, t, q)));
    let replies = bench.replies();
    assert!(
        running_trajectory(&bench.engine, 41),
        "a recovery start from CrankHold at rest was refused: {replies:?}"
    );
    assert_eq!(reply_code(&replies, 51), Some((true, "start recovery")));
}

/// A recovery start whose first point does not continue the held cranks is refused as
/// discontinuous, not with the generic start-recovery code.
#[test]
fn start_recovery_refusal_names_a_discontinuous_first_point() {
    let (mut bench, mut t, q) = bench_on_zero();
    let poses: Vec<[f64; LEGS]> = (0..=64).map(|_| [0.0, 0.0, 20.0, 0.0, 0.0, 0.0]).collect();
    assert!(
        bench
            .trajs
            .push(StagedTrajectory::new(61, 61, DT, poses, true))
            .is_ok()
    );
    t += DT;
    bench.tick(t, Some(status(4, BoardState::On, t, q)));
    assert!(
        !bench.engine.trajectory_starts_at_command(),
        "premise: a plan at z=20 must not continue the zero-pose cranks"
    );
    bench.action(
        62,
        RtAction::StartRecovery {
            traj_id: 61,
            expires_at: t + 0.1,
        },
    );
    t += DT;
    bench.tick_at(t, t, Some(status(5, BoardState::On, t, q)));
    let replies = bench.replies();
    assert_eq!(
        reply_code(&replies, 62),
        Some((false, "discontinuous start")),
        "{replies:?}"
    );
}

/// A recovery start with nothing staged says the store is empty.
#[test]
fn start_recovery_with_no_staged_trajectory_says_empty() {
    let (mut bench, mut t, q) = bench_on_zero();
    bench.action(
        63,
        RtAction::StartRecovery {
            traj_id: 99,
            expires_at: t + 0.1,
        },
    );
    t += DT;
    bench.tick_at(t, t, Some(status(4, BoardState::On, t, q)));
    let replies = bench.replies();
    assert_eq!(
        reply_code(&replies, 63),
        Some((false, "empty trajectory")),
        "{replies:?}"
    );
}

/// The plain trajectory start names the same discontinuous refusal in its reply code.
#[test]
fn a_discontinuous_trajectory_start_names_its_refusal() {
    let (mut bench, mut t, q) = bench_on_zero();
    let poses: Vec<[f64; LEGS]> = (0..=64).map(|_| [0.0, 0.0, 20.0, 0.0, 0.0, 0.0]).collect();
    assert!(
        bench
            .trajs
            .push(StagedTrajectory::new(71, 71, DT, poses, false))
            .is_ok()
    );
    t += DT;
    bench.tick(t, Some(status(4, BoardState::On, t, q)));
    bench.cmd(
        72,
        EngineCmd::StartTrajectory {
            id: 71,
            start_t: 0.0,
        },
    );
    t += DT;
    bench.tick_at(t, t, Some(status(5, BoardState::On, t, q)));
    let replies = bench.replies();
    assert_eq!(
        reply_code(&replies, 72),
        Some((false, "discontinuous start")),
        "{replies:?}"
    );
}
