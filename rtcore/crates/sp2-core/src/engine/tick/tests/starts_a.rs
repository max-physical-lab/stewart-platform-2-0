#[cfg(all(test, machine = "stewart"))]
use super::super::*;
use super::common::*;

/// While the held cranks have no platform pose, `setpoint` is a stale pose: a pose
/// target seeded from it (`tick.rs` `SetPoseTarget`) commands `IK(setpoint)`, a step
/// from the held cranks. The pose command must be refused instead.
#[test]
fn pose_targets_are_refused_while_the_held_crank_has_no_pose() {
    let ik = symmetric_ik();
    let q_end = past_edge_cranks(&ik);
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (t, _seq, _q) = brake_to_crank_hold_without_pose(&mut eng, q_end);
    assert!(
        !eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: eng.setpoint,
            expires_at: t + 1.0,
        }),
        "a pose target from cranks with no pose must be refused"
    );
}

/// The same stale-setpoint step through a trajectory: a first point at the last
/// solvable pose is not continuous with the held cranks and must be refused.
#[test]
fn trajectories_are_refused_from_held_crank_without_pose_on_a_far_first_point() {
    let ik = symmetric_ik();
    let q_end = past_edge_cranks(&ik);
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (t, _seq, _q) = brake_to_crank_hold_without_pose(&mut eng, q_end);
    let stale = eng.setpoint;
    let q_stale = eng.ik.solve(&stale, Some(&q_end), None).unwrap();
    assert!(
        (0..AXES).any(|i| (q_stale[i] - q_end[i]).abs() > 0.05f64.to_radians()),
        "premise: IK(stale setpoint) must be far from the held cranks"
    );
    stage_still_trajectory(&mut eng, 1, stale);
    assert!(
        !eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a trajectory starting at the stale pose must be refused"
    );
}

/// The recovery-shaped start stays possible: a trajectory whose first point is the
/// held cranks' own pose (IK back to the sent cranks) is continuous even though the
/// engine's seeded FK cannot place those cranks (its far seeds are throttled) — the
/// host's FK of the measured cranks finds the pose the engine's seeded solve missed.
#[test]
fn a_trajectory_starting_at_the_held_crank_pose_is_accepted_without_a_seeded_pose() {
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    // A pose that is reachable, that the seeded FK finds only through its throttled
    // far seeds, and that the throttled solve misses: searched, not assumed.
    let mut found = None;
    let mut z = edge;
    while z > 0.0 {
        if let Ok(qz) = ik.solve(&[0.0, 0.0, z, 0.0, 0.0, 0.0], None, None) {
            let (mut g1, mut f1) = (ZERO_POSE, 1.0e18);
            let throttled_misses = solve_fk_seeded(&ik, 0.0, &qz, &mut g1, &mut f1).is_none();
            let (mut g2, mut f2) = (ZERO_POSE, f64::NEG_INFINITY);
            let seeded_finds = solve_fk_seeded(&ik, 0.0, &qz, &mut g2, &mut f2).is_some();
            if throttled_misses && seeded_finds {
                found = Some(([0.0, 0.0, z, 0.0, 0.0, 0.0], qz));
                break;
            }
        }
        z -= 0.25;
    }
    let (pose_star, q_star) = found.expect("a seeded-only-missed pose below the edge");
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = on_at(&mut eng, q_star);
    eng.mode = ControlMode::CrankHold { q: q_star };
    eng.machine.far_t = t;
    for _ in 0..2 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "hold tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert!(
        eng.unreachable,
        "premise: the throttled seeded FK must miss the held cranks"
    );
    stage_still_trajectory(&mut eng, 7, pose_star);
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a first point at the held cranks' pose must be accepted"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "recovery tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        assert!(
            (0..AXES).all(|i| q_sim[i].to_bits() == q_star[i].to_bits()),
            "the accepted start stepped off the held cranks"
        );
    }
}

/// A trajectory's first point must continue the command already sent, whatever the
/// mode: starting one elsewhere steps the sent cranks by the gap in one tick.
#[test]
fn a_trajectory_must_start_at_the_commanded_cranks() {
    let ik = symmetric_ik();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (t, _seq, _q) = bring_on(&mut eng, q_zero);
    stage_still_trajectory(&mut eng, 1, [0.0, 0.0, 20.0, 0.0, 0.0, 0.0]);
    assert!(
        !eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a first point away from the commanded cranks must be refused"
    );
    stage_still_trajectory(&mut eng, 2, ZERO_POSE);
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a first point at the commanded cranks must be accepted"
    );
}

/// With a live trim the sent cranks are the raw cranks less the trim, and the first
/// trajectory tick sends its first point less the same trim: continuity is judged in
/// sent cranks, so a first point at the held pose is accepted (and a far one still
/// refused) while the trim is live — the emulated machine's every move.
#[test]
fn a_trajectory_must_start_at_the_sent_cranks_when_the_trim_is_live() {
    let ik = symmetric_ik();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur: [f64; AXES] = [0.1f64.to_radians(); AXES];
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    eng.trim.cur = Some(cur);
    eng.trim.cal = Some(cur);
    eng.last_sent = None;
    eng.accel.reset();
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "setup tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    let sent: [f64; AXES] = core::array::from_fn(|i| q_zero[i] - cur[i]);
    assert_eq!(
        q_sim, sent,
        "premise: the held tick sends the trimmed cranks"
    );
    stage_still_trajectory(&mut eng, 1, [0.0, 0.0, 20.0, 0.0, 0.0, 0.0]);
    assert!(
        !eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a far first point must still be refused with the trim live"
    );
    stage_still_trajectory(&mut eng, 2, ZERO_POSE);
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a first point at the held pose must be accepted with the trim live"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "start tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        assert_eq!(
            q_sim, sent,
            "the accepted start stepped off the sent cranks"
        );
    }
}
