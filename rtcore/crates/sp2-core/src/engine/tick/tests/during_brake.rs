#[cfg(test)]
use super::super::*;
use super::common::*;

/// A moving trajectory braked by a Hold: the engine mid-plan, `raw_vel` past one guard tick,
/// then braked into `CrankBrake`. Returns the engine still braking.
fn braking_from_trajectory() -> (ControlEngine, f64, u16, [f64; LEGS]) {
    let ik = symmetric_ik();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 256);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    let poses: Vec<[f64; LEGS]> = (0..=200)
        .map(|k| {
            let u = f64::from(k) / 200.0;
            [0.0, 0.0, 20.0 * (u * u * (3.0 - 2.0 * u)), 0.0, 0.0, 0.0]
        })
        .collect();
    assert!(
        eng.traj
            .load(1, DT, &poses, &crate::engine::spline_curvature(&poses))
    );
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory {
        id: eng.traj.id(),
        start_t: t
    }));
    for _ in 0..100 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(out.tripped.is_none(), "the move tripped: {:?}", out.tripped);
        q_sim = out.send_q.unwrap();
    }
    let v_max = A_G.to_radians() / eng.rate_hz;
    assert!(
        eng.raw_vel.iter().any(|v| v.abs() > v_max),
        "premise: mid-plan the commanded velocity must exceed one guard tick: {:?}",
        eng.raw_vel
    );
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the Hold mid-plan must brake, mode {:?}",
        eng.mode.kind()
    );
    (eng, t, seq, q_sim)
}

/// Runs the brake to its `CrankHold` end, asserting no tick trips.
fn run_brake_to_hold(eng: &mut ControlEngine, t: &mut f64, seq: &mut u16, q_sim: &mut [f64; LEGS]) {
    for _ in 0..600 {
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
            return;
        }
        let out = tick(eng, t, seq, BoardState::On, *q_sim);
        assert!(
            out.tripped.is_none(),
            "the brake tripped: {:?}",
            out.tripped
        );
        *q_sim = out.send_q.unwrap();
    }
    panic!("premise: the brake must end in CrankHold");
}

/// A pose stream must not take over while the crank brake owns the command: accepting it
/// reseeds the pose filter at rest, discarding the velocity the brake is commanding in one
/// tick — the #1685 trip through the brake door (the stream refusal for `Trajectory` alone
/// does not cover it, because a Hold mid-trajectory enters the brake with the hold acked).
#[test]
fn a_pose_stream_during_crank_brake_is_refused() {
    let (mut eng, mut t, mut seq, mut q_sim) = braking_from_trajectory();
    let target = eng.setpoint;
    assert!(
        !eng.apply_cmd(EngineCmd::SetPoseTarget {
            exposure_s: None,
            pose: target,
            expires_at: t + 1.0,
        }),
        "a stream takeover mid-brake reseeds the filter at rest and discards the brake velocity"
    );
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the refusal leaves the brake owning the command"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "the refused takeover's next tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    run_brake_to_hold(&mut eng, &mut t, &mut seq, &mut q_sim);
    let target = eng.setpoint;
    assert!(
        eng.apply_cmd(EngineCmd::SetPoseTarget {
            exposure_s: None,
            pose: target,
            expires_at: t + 1.0,
        }),
        "from the braked rest the stream takeover must be taken"
    );
}

/// A second Hold while the crank brake runs re-enters the brake from the last commanded
/// velocity, continuing the stop. Falling through to `Hold{setpoint}` instead would freeze
/// the remaining brake velocity in one tick — the #1684 trip on the stop itself.
#[test]
fn a_second_hold_during_crank_brake_reenters_the_brake() {
    let (mut eng, mut t, mut seq, mut q_sim) = braking_from_trajectory();
    for _ in 0..5 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "the brake tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: still braking after five ticks, mode {:?}",
        eng.mode.kind()
    );
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "the second Hold must re-enter the brake, not freeze at the setpoint: mode {:?}",
        eng.mode.kind()
    );
    run_brake_to_hold(&mut eng, &mut t, &mut seq, &mut q_sim);
}

/// A trajectory start in the brake's tail — velocity already inside one guard tick, so the
/// at-rest check passes, position-continuous — is still refused while the brake owns the
/// command: accepting it would discard the tail the brake is still commanding.
#[test]
fn a_trajectory_start_during_the_brake_tail_is_refused() {
    let (mut eng, mut t, mut seq, mut q_sim) = braking_from_trajectory();
    for _ in 0..600 {
        if matches!(eng.mode, ControlMode::CrankBrake { .. }) && eng.commanded_at_rest() {
            break;
        }
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "the brake tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }) && eng.commanded_at_rest(),
        "premise: the tail must be at rest inside the brake, mode {:?} raw_vel {:?}",
        eng.mode.kind(),
        eng.raw_vel
    );
    let at_rest_pose = eng.setpoint;
    stage_still_trajectory(&mut eng, 2, at_rest_pose);
    assert!(
        eng.trajectory_starts_at_command(),
        "premise: the first point must be position-continuous, so only the brake refuses"
    );
    assert!(
        !eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a start while the brake owns the command must be refused"
    );
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the refusal leaves the brake owning the command"
    );
    run_brake_to_hold(&mut eng, &mut t, &mut seq, &mut q_sim);
    let braked_pose = eng.setpoint;
    stage_still_trajectory(&mut eng, 3, braked_pose);
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "from the braked rest the same-shaped start must be accepted"
    );
}
