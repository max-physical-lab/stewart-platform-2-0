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
    let v0: [f64; LEGS] =
        core::array::from_fn(|i| 0.05 * (q_edge[i] - q_m5[i]).signum());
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
        assert!(out.tripped.is_none(), "setup tick tripped: {:?}", out.tripped);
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
