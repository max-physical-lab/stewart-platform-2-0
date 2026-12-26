#[cfg(test)]
use super::super::*;
use super::common::*;

/// A trim drop must never step the sent command: `trim.rs` drops `cur` when
/// `FK(sent + target)` fails, and every mode that does not re-seat its target
/// would send the untrimmed cranks next tick — a step of `|cur|` in one tick.
/// In `CrankHold` the sent cranks must repeat after the drop.
#[test]
fn trim_drop_in_crank_hold_keeps_the_sent_command() {
    use crate::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let q_edge = ik
        .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur0: [f64; LEGS] = [0.1f64.to_radians(); LEGS];
    // A cal whose `sent + target` check lands past the FK edge: the drop's premise.
    let cal_bad: [f64; LEGS] =
        core::array::from_fn(|i| q_edge[i] - q_zero[i] + (q_edge[i] - q_m5[i]) * 2.0 + cur0[i]);
    let check_q: [f64; LEGS] = core::array::from_fn(|i| q_zero[i] - cur0[i] + cal_bad[i]);
    assert!(
        ik.forward(&check_q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: sent+target must be FK-unsolvable"
    );

    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    eng.mode = ControlMode::CrankHold { q: q_zero };
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.trim.frozen = false;
    // The manually injected trim is a setup teleport, not a command: judge the
    // ticks from here fresh, as `on_at` does.
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    let mut sent_hist: Vec<[f64; LEGS]> = Vec::new();
    // One tick with the trim live and the check passing: sent = q - cur.
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "setup tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    sent_hist.push(q_sim);
    assert!(
        eng.trim.cur.is_some(),
        "premise: the trim must be live before the drop"
    );
    // The drop tick: the check fails, the trim drops, sent is still q - cur.
    eng.trim.cal = Some(cal_bad);
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "drop tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    sent_hist.push(q_sim);
    assert!(
        eng.trim.frozen && eng.trim.cur.is_none(),
        "premise: the drop froze the trim at none"
    );
    // The drop's intake window: the held cranks changed to the dropped sent cranks, whose
    // pose nothing has judged yet, so the window must read as held without a pose and a
    // pose target drained in it must be refused instead of seeded from the stale setpoint.
    assert!(
        eng.held_without_pose(),
        "the drop window must read as held without a pose"
    );
    assert!(
        !eng.apply_cmd(EngineCmd::SetPoseTarget {
            exposure_s: None,
            pose: eng.setpoint,
            expires_at: t + 1.0,
        }),
        "a pose target in the drop window must be refused"
    );
    // The next ticks: only the re-seat keeps the sent command where the drop left it.
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-drop tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        sent_hist.push(q_sim);
    }
    let max_acc = sent_hist
        .windows(3)
        .map(|w| {
            (0..LEGS)
                .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                .fold(0.0, f64::max)
                .to_degrees()
        })
        .fold(0.0, f64::max);
    assert!(
        max_acc < 5000.0,
        "the trim drop stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
    let dropped_sent = sent_hist[1];
    for (k, q) in sent_hist.iter().enumerate().skip(2) {
        assert!(
            (0..LEGS).all(|i| q[i].to_bits() == dropped_sent[i].to_bits()),
            "tick {k} after the drop stepped off the dropped sent cranks"
        );
    }
}

/// A trim drop in `Trajectory` freezes the trim at the dropped value instead of
/// dropping it (`reseat_after_trim_drop`): `eng.q` must stay in raw space, or the
/// intake window until the next tick double-subtracts the trim in
/// `sent_cranks_now` and a legitimate start is judged displaced by `|cur|`.
#[test]
fn a_trajectory_started_in_the_trim_drop_window_is_judged_at_the_sent_cranks() {
    use crate::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let q_edge = ik
        .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur0: [f64; LEGS] = [0.1f64.to_radians(); LEGS];
    // A cal whose `sent + target` check lands past the FK edge: the drop's premise.
    let cal_bad: [f64; LEGS] =
        core::array::from_fn(|i| q_edge[i] - q_zero[i] + (q_edge[i] - q_m5[i]) * 2.0 + cur0[i]);
    let check_q: [f64; LEGS] = core::array::from_fn(|i| q_zero[i] - cur0[i] + cal_bad[i]);
    assert!(
        ik.forward(&check_q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: sent+target must be FK-unsolvable"
    );

    let mut eng = ControlEngine::new(ik, None, 800.0, 128);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    // Long enough that the mode is still `Trajectory` on the drop tick.
    let still = vec![ZERO_POSE; 64];
    assert!(
        eng.traj
            .load(1, DT, &still, &crate::engine::spline_curvature(&still))
    );
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "premise: the still start must be accepted"
    );
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "setup tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    assert!(eng.trim.cur.is_some(), "premise: the trim must be live");
    let mut hist = vec![q_sim];
    // The drop tick: in `Trajectory` the reseat freezes the trim at the dropped value.
    eng.trim.cal = Some(cal_bad);
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "drop tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    hist.push(q_sim);
    assert!(
        eng.trim.cur.is_some() && eng.trim.frozen,
        "premise: the Trajectory arm must have frozen the trim at the dropped cur"
    );
    assert_eq!(
        eng.trim_drops(),
        1,
        "the freeze at the dropped value must not take the drop back (#1995: a Go in Trajectory hid its own drop)"
    );
    assert!(
        matches!(eng.mode, ControlMode::Trajectory { .. }),
        "premise: the drop must land in the Trajectory freeze arm"
    );
    // The intake window: no tick has overwritten `eng.q` since the drop.

    stage_still_trajectory(&mut eng, 2, ZERO_POSE);
    assert!(
        eng.trajectory_starts_at_command(),
        "a start in the trim-drop window must be judged at the sent cranks, not displaced by cur"
    );
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a start in the trim-drop window at the held pose must be accepted"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-start tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    let max_acc = hist
        .windows(3)
        .map(|w| {
            (0..LEGS)
                .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                .fold(0.0, f64::max)
                .to_degrees()
        })
        .fold(0.0, f64::max);
    assert!(
        max_acc < 5000.0,
        "the window start stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}

/// Starting a trajectory discards the velocity the last tick commanded: a rest-start plan's
/// first tick reads `v/DT` on the accel guard. Position continuity alone is not enough — a
/// start from a moving stream or trajectory, first point exactly at the current pose, is
/// refused while the commanded crank velocity discarded would read over `A_G`.
#[test]
fn a_trajectory_start_from_moving_cranks_is_refused_on_velocity_alone() {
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
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "premise: the start from rest must be accepted"
    );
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
    // A still plan whose first point is exactly the pose being passed through now.
    let here = eng.setpoint;
    stage_still_trajectory(&mut eng, 2, here);
    assert!(
        eng.trajectory_starts_at_command(),
        "premise: the first point is position-continuous"
    );
    assert!(
        !eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a start discarding a guard-tick of velocity must be refused on velocity alone"
    );
    // Braked to rest, the same-shaped start (first point at the held pose) is taken again.
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the Hold mid-plan must brake, mode {:?}",
        eng.mode.kind()
    );
    for _ in 0..400 {
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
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
        matches!(eng.mode, ControlMode::CrankHold { .. }),
        "premise: the brake must end in CrankHold"
    );
    let held = eng.setpoint;
    stage_still_trajectory(&mut eng, 3, held);
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a start from the braked-to-rest cranks must be accepted"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-start tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
}

/// A trajectory may start while the trim is still ramping: `cur` is subtracted on both
/// sides of the start check, so it cancels, and the ramp's own accel is already reserved
/// inside `A_G`. `cur ≠ target` with a live ramp velocity is the mid-ramp state no live-trim
/// start test had covered.
#[test]
fn a_trajectory_may_start_while_the_trim_is_mid_ramp() {
    let ik = symmetric_ik();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur_mid: [f64; LEGS] = [0.1f64.to_radians(); LEGS];
    let target: [f64; LEGS] = [0.2f64.to_radians(); LEGS];
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    eng.trim.cur = Some(cur_mid);
    eng.trim.target = Some(target);
    eng.trim.cal = Some(target);
    eng.trim.vel = Some([0.03; LEGS]);
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    stage_still_trajectory(&mut eng, 1, ZERO_POSE);
    assert!(
        eng.trajectory_starts_at_command(),
        "premise: mid-ramp, cur cancels on both sides of the check"
    );
    assert!(
        eng.apply_cmd(EngineCmd::StartTrajectory {
            id: eng.traj.id(),
            start_t: t
        }),
        "a start with the trim mid-ramp must be accepted"
    );
    let mut hist = Vec::new();
    for k in 0..60 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "mid-ramp start tick {k} tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
        if k == 9 {
            let cur = eng.trim.cur.expect("the trim stays live");
            assert!(
                cur[0] > cur_mid[0],
                "premise: ten ticks in, the ramp must have moved cur toward the target: {cur:?}"
            );
        }
    }
    let max_acc = hist
        .windows(3)
        .map(|w| {
            (0..LEGS)
                .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                .fold(0.0, f64::max)
                .to_degrees()
        })
        .fold(0.0, f64::max);
    assert!(
        max_acc < 5000.0,
        "the mid-ramp start stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}

/// A pose stream must not take over mid-trajectory (#1685): the takeover reseeds the pose
/// filter at rest, discarding the velocity the trajectory is commanding in one tick — the
/// same one-tick velocity discard as a moving trajectory start, through the stream door.
/// The target is refused while the trajectory owns the command (streams are resent, so the
/// takeover lands once the command is at rest); from the braked rest it is taken.
#[test]
fn a_pose_stream_mid_trajectory_is_refused_until_rest() {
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
    let target = eng.setpoint;
    assert!(
        !eng.apply_cmd(EngineCmd::SetPoseTarget {
            exposure_s: None,
            pose: target,
            expires_at: t + 1.0,
        }),
        "a stream takeover mid-trajectory reseeds the filter at rest and discards the \
         commanded velocity in one tick"
    );
    assert!(
        matches!(eng.mode, ControlMode::Trajectory { .. }),
        "premise: the refusal leaves the trajectory owning the command"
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
    // Braked to rest, the same-shaped stream target is taken.
    assert!(eng.apply_cmd(EngineCmd::Hold));
    for _ in 0..400 {
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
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
        matches!(eng.mode, ControlMode::CrankHold { .. }),
        "premise: the brake must end in CrankHold"
    );
    let target = eng.setpoint;
    assert!(
        eng.apply_cmd(EngineCmd::SetPoseTarget {
            exposure_s: None,
            pose: target,
            expires_at: t + 1.0,
        }),
        "from rest the stream takeover must be taken"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-takeover tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
}
