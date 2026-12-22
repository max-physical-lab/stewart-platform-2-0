#[cfg(test)]
use super::super::*;
use super::common::*;

/// A `CrankBrake` under a live trim, braking along the outward crank direction (the direction
/// the FK edge lies in, so the drop premise holds on every leg).
fn braking_engine() -> (ControlEngine, f64, u16, [f64; LEGS], [f64; LEGS]) {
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
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    let v0: [f64; LEGS] = core::array::from_fn(|i| 0.05 * (q_edge[i] - q_m5[i]).signum());
    eng.mode = ControlMode::CrankBrake {
        q0: q_zero,
        v0,
        t0: t,
        dur: 0.4,
    };
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.trim.frozen = false;
    // The crafted brake and trim are a setup teleport, not a command: judge the ticks
    // from here fresh, as `on_at` does.
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    for _ in 0..2 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "setup tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert!(
        eng.trim.cur.is_some(),
        "premise: the trim must be live before the drop"
    );
    eng.trim.cal = Some(cal_bad);
    (eng, t, seq, q_sim, cur0)
}

/// The drop tick of the `CrankBrake` trim drop: the check fails and the trim drops,
/// the sent command unchanged.
fn drop_tick(
    eng: &mut ControlEngine,
    t: &mut f64,
    seq: &mut u16,
    q_sim: &mut [f64; LEGS],
) -> [f64; LEGS] {
    let out = tick(eng, t, seq, BoardState::On, *q_sim);
    assert!(
        out.tripped.is_none(),
        "drop tick tripped: {:?}",
        out.tripped
    );
    *q_sim = out.send_q.unwrap();
    assert!(
        eng.trim.cal.is_none() && eng.trim.cur.is_none(),
        "premise: the drop cleared cal and cur"
    );
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the drop must land during the crank brake"
    );
    *q_sim
}

/// A Hold re-entering the brake in the intake window right after a trim drop brakes from
/// the raw-velocity tracker, which was updated before the drop in the pre-drop crank space:
/// unshifted, the re-entry steps the sent command by the dropped trim in one tick (#1684).
#[test]
fn a_hold_reentering_right_after_a_trim_drop_brake_does_not_step() {
    let (mut eng, mut t, mut seq, mut q_sim, _cur0) = braking_engine();
    let sent = drop_tick(&mut eng, &mut t, &mut seq, &mut q_sim);
    assert!(
        (0..LEGS).all(|i| (eng.last_raw_q[i] - sent[i]).abs() <= 1e-12),
        "the drop left last_raw_q in the pre-drop crank space: {:?} vs sent {sent:?}",
        eng.last_raw_q
    );
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the Hold must re-enter the brake, mode {:?}",
        eng.mode.kind()
    );
    let mut hist = vec![sent];
    for _ in 0..50 {
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
            break;
        }
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "the re-entered brake tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    assert!(
        matches!(eng.mode, ControlMode::CrankHold { .. }),
        "premise: the re-entered brake must end in CrankHold"
    );
    let max_acc = max_accel_deg(&hist);
    assert!(
        max_acc < 5000.0,
        "the re-entry stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}

/// One tick after the drop, the raw velocity averages the reseated brake curve against the
/// tracker's last raw cranks: unshifted, it reads a spike of `cur/dt` and the next Hold
/// re-enters the brake in reverse. The fold itself is pinned by the same window: without
/// it the first post-drop tick steps by the dropped trim.
#[test]
fn a_trim_drop_during_crank_brake_folds_into_q0_and_keeps_the_raw_velocity() {
    let (mut eng, mut t, mut seq, mut q_sim, _cur0) = braking_engine();
    let sent = drop_tick(&mut eng, &mut t, &mut seq, &mut q_sim);
    let mut hist = vec![sent];
    // One tick on the folded brake curve, then the Hold re-entry the spike would poison.
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "the first post-drop tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    hist.push(q_sim);
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the Hold must re-enter the brake, mode {:?}",
        eng.mode.kind()
    );
    for _ in 0..50 {
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
            break;
        }
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "the re-entered brake tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    let max_acc = max_accel_deg(&hist);
    assert!(
        max_acc < 5000.0,
        "the drop or the re-entry stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}

/// A trim drop in `Hold` whose sent cranks have no pose reseats into `CrankHold` at the sent
/// cranks, keeping the sent command. The drop's intake window must already read as held
/// without a pose: `setpoint` still describes the pre-drop cranks, so a pose target drained
/// there would be seeded from it and step by the dropped trim on its first tick.
#[test]
fn a_trim_drop_in_hold_past_the_fk_edge_reseats_to_crank_hold_without_a_pose() {
    use crate::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let pose_edge = [0.0, 0.0, edge, 0.0, 0.0, 0.0];
    let q_edge = ik.solve(&pose_edge, None, None).unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let dq: [f64; LEGS] = core::array::from_fn(|i| q_edge[i] - q_m5[i]);
    // The hold sits 5 mm below the edge, where the seeded FK still places the cranks
    // (at the edge itself it does not, and the engine would sit in lost-pose instead).
    let pose_below = [0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0];
    // A trim that pushes the sent cranks from q_m5 past the FK edge: sent = q_edge + dq/2.
    let cur0: [f64; LEGS] = core::array::from_fn(|i| -dq[i] * 1.5);
    let sent_edge: [f64; LEGS] = core::array::from_fn(|i| q_m5[i] - cur0[i]);
    let (mut guess, mut far) = (ZERO_POSE, f64::NEG_INFINITY);
    assert!(
        solve_fk_seeded(&ik, 0.0, &sent_edge, &mut guess, &mut far).is_none(),
        "premise: the sent cranks must have no pose"
    );
    assert!(
        ik.forward(&sent_edge, &pose_below, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: no seed places the sent cranks"
    );
    // A cal whose `sent + target` check lands past the edge: the drop's premise.
    let cal_bad: [f64; LEGS] = core::array::from_fn(|i| dq[i] * 1.5);
    let check_q: [f64; LEGS] = core::array::from_fn(|i| sent_edge[i] + cal_bad[i]);
    assert!(
        ik.forward(&check_q, &pose_below, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: sent+target must be FK-unsolvable"
    );

    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    // Brought on at the below-edge cranks themselves: teleporting the encoder feed there
    // afterwards would judge a relabel instead.
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_m5);
    assert!(
        !eng.lost_pose,
        "premise: the seeded FK must place the below-edge cranks"
    );
    eng.mode = ControlMode::Hold { pose: pose_below };
    eng.q = q_m5;
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.trim.frozen = false;
    // Injecting the whole trim in one tick would step the sent cranks by |cur0| against
    // the encoder feed (a Jump): ramp it in over steps the guard reads as ordinary
    // motion, judging each step fresh as `on_at` does. `cal` follows `cur` each step,
    // so the drop check (sent + target = q_m5) keeps passing.
    for k in 1..=16 {
        let f = f64::from(k) / 16.0;
        let cur_k: [f64; LEGS] = core::array::from_fn(|i| cur0[i] * f);
        eng.trim.cur = Some(cur_k);
        eng.trim.cal = Some(cur_k);
        eng.last_sent = None;
        eng.accel.reset();
        eng.switch.reset();
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "injection step {k} tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert!(
        eng.trim.cur.is_some(),
        "premise: the trim must be live before the drop"
    );
    // The drop tick: the check fails; the Hold arm's FK of the sent cranks fails too.
    eng.trim.cal = Some(cal_bad);
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "drop tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    let dropped_sent = q_sim;
    assert!(
        eng.trim.cal.is_none() && eng.trim.cur.is_none(),
        "premise: the drop cleared cal and cur"
    );
    assert!(
        matches!(eng.mode, ControlMode::CrankHold { .. }),
        "premise: the Hold FK-fail arm must reseat into CrankHold, mode {:?}",
        eng.mode.kind()
    );
    // The intake window the drop opened, before any tick re-judges the held cranks.
    assert!(
        eng.held_without_pose(),
        "the drop window must read as held without a pose"
    );
    assert!(
        !eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: eng.setpoint,
            expires_at: t + 1.0,
        }),
        "a pose target in the drop window must be refused, not seeded from the stale setpoint"
    );
    assert!(
        (0..LEGS).all(|i| (eng.last_raw_q[i] - dropped_sent[i]).abs() <= 1e-9),
        "the drop left last_raw_q in the pre-drop crank space"
    );
    let mut hist = vec![dropped_sent];
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-drop tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
        assert!(
            (0..LEGS).all(|i| q_sim[i].to_bits() == dropped_sent[i].to_bits()),
            "the post-drop tick stepped off the dropped sent cranks"
        );
    }
    assert!(
        max_accel_deg(&hist) < 5000.0,
        "the trim drop stepped the sent command"
    );
}

/// A trim drop in `PoseStream` whose sent cranks still have a pose reseats the filter at
/// that pose: the stream continues from the dropped sent cranks instead of stepping back
/// to the pre-drop filter state by the dropped trim.
#[test]
fn a_trim_drop_in_pose_stream_reseats_the_filter_at_the_sent_pose() {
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

    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    assert!(
        eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: ZERO_POSE,
            expires_at: t + 10.0,
        }),
        "premise: the stream must be accepted from rest"
    );
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.trim.frozen = false;
    // The injected trim is a setup teleport, not a command: judge the ticks from
    // here fresh, as `on_at` does.
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    let mut hist = Vec::new();
    for _ in 0..2 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "setup tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    assert!(
        eng.trim.cur.is_some(),
        "premise: the trim must be live before the drop"
    );
    // The drop tick: the check fails; FK of the sent cranks (near the zero pose) succeeds.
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
        eng.trim.cal.is_none() && eng.trim.cur.is_none(),
        "premise: the drop cleared cal and cur (fold arm, not the freeze arm)"
    );
    assert!(
        matches!(eng.mode, ControlMode::PoseStream { .. }),
        "premise: the stream must keep owning the command"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-drop tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    let max_acc = max_accel_deg(&hist);
    assert!(
        max_acc < 5000.0,
        "the trim drop stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}
