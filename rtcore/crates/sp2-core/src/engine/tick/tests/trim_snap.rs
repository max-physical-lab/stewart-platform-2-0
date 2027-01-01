//! A trim taken whole while the drives are on is not motion (#2048): its step must not be read as a
//! crank speed by the encoder rate, or the Hold after the invalidation is put off by the step times
//! the age of the read over the time between reads.
#[cfg(all(test, machine = "stewart"))]
use super::super::*;
use super::common::*;
use crate::engine::Abandon;
use crate::wire::{BoardState, DriveState, QOK_ALL};

/// Reads are 2 ms old, as in the issue's evidence run.
const READ_AGE_S: f64 = 0.002;

fn aged_status(seq: u16, t: f64, q: [f64; AXES]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: BoardState::On,
        drives: [DriveState::On; AXES],
        clearable: true,
        now_s: t,
        off_s: 0.0,
        t_s: [t - READ_AGE_S; AXES],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: seq,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

fn aged_tick(
    eng: &mut ControlEngine,
    t: &mut f64,
    seq: &mut u16,
    q_sim: [f64; AXES],
) -> TickOutput {
    *t += DT;
    *seq += 1;
    eng.step(TickInput {
        t: *t,
        link_t: *t,
        link_up: true,
        status: Some(aged_status(*seq, *t, q_sim)),
        emergency_stop: false,
    })
}

/// On, the zeros told, a Stop after 0.1 s of their ramp, settled frozen short of them, then the
/// motion invalidated as on a link interruption while the board stays on. Returns the engine and
/// the last command sent before the snap tick, with the zeros given.
fn frozen_short_of_the_zeros(
    zeros_deg: f64,
) -> (ControlEngine, f64, u16, [f64; AXES], [f64; AXES]) {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q0);
    let cal = [zeros_deg.to_radians(); AXES];
    assert!(eng.apply_cmd(EngineCmd::SetCalZero(Some(cal))));
    for _ in 0..80 {
        let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
        assert_eq!(out.tripped, None, "the ramp tripped: {:?}", out.tripped);
        q_sim = out.send_q.unwrap();
    }
    assert!(eng.apply_cmd(EngineCmd::Stop), "the Stop refused");
    for _ in 0..40 {
        let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
        assert_eq!(out.tripped, None, "the settle tripped: {:?}", out.tripped);
        q_sim = out.send_q.unwrap();
    }
    let cur = eng.trim.cur.expect("the trim is live");
    let remaining = (cal[0] - cur[0]).to_degrees();
    assert!(
        remaining > 0.2,
        "premise: the frozen trim stands {remaining} deg short of the zeros"
    );
    eng.invalidate_motion(Abandon::LinkInterrupted);
    (eng, t, seq, q_sim, cal)
}

#[test]
fn a_trim_taken_whole_on_the_snap_tick_steps_no_sent_crank() {
    for zeros_deg in [0.5, 1.0, 1.5, 2.0] {
        let (mut eng, mut t, mut seq, q_sim, cal) = frozen_short_of_the_zeros(zeros_deg);
        let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
        assert_eq!(out.tripped, None, "zeros {zeros_deg}: {:?}", out.tripped);
        assert_eq!(eng.trim.cur, Some(cal), "premise: the trim was taken whole");
        let sent = out.send_q.expect("the snap tick sends");
        let step_deg = (0..AXES)
            .map(|i| (sent[i] - q_sim[i]).abs().to_degrees())
            .fold(0.0, f64::max);
        assert!(
            step_deg < 0.05,
            "zeros {zeros_deg} deg: the sent cranks stepped {step_deg} deg in one tick"
        );
    }
}

#[test]
fn a_trim_taken_whole_on_a_tick_without_a_status_steps_no_crank_on_the_next_read() {
    let (mut eng, mut t, mut seq, q_sim, cal) = frozen_short_of_the_zeros(2.0);
    t += DT;
    let out = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: None,
        emergency_stop: false,
    });
    assert_eq!(out.send_q, None, "nothing is driven without a status");
    assert_eq!(eng.trim.cur, Some(cal), "premise: the trim was taken whole");
    let raw_vel_deg = eng
        .raw_vel
        .iter()
        .map(|v| v.abs().to_degrees())
        .fold(0.0, f64::max);
    assert!(
        raw_vel_deg < 1.0,
        "the snap tick read a crank speed of {raw_vel_deg} deg/s"
    );
    assert!(
        eng.commanded_at_rest(),
        "the snap tick left the command moving"
    );
    let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    let raw_vel_deg = eng
        .raw_vel
        .iter()
        .map(|v| v.abs().to_degrees())
        .fold(0.0, f64::max);
    assert!(
        raw_vel_deg < 1.0,
        "the first read after read {raw_vel_deg} deg/s"
    );
    let sent = out.send_q.expect("the next read sends");
    let step_deg = (0..AXES)
        .map(|i| (sent[i] - q_sim[i]).abs().to_degrees())
        .fold(0.0, f64::max);
    assert!(
        step_deg < 0.05,
        "the sent cranks stepped {step_deg} deg on the read after the snap"
    );
}

fn max_rate_deg(qd: &[f64; AXES]) -> f64 {
    qd.iter().map(|v| v.abs().to_degrees()).fold(0.0, f64::max)
}

fn sent_step_deg(sent: &[f64; AXES], prev: &[f64; AXES]) -> f64 {
    (0..AXES)
        .map(|i| (sent[i] - prev[i]).abs().to_degrees())
        .fold(0.0, f64::max)
}

#[test]
fn two_snaps_before_the_next_read_step_no_crank_and_read_no_speed() {
    let (mut eng, mut t, mut seq, q_sim, cal) = frozen_short_of_the_zeros(2.0);
    for zeros in [cal, [3.0f64.to_radians(); AXES]] {
        if zeros != cal {
            assert!(eng.apply_cmd(EngineCmd::SetCalZero(Some(zeros))));
        }
        t += DT;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: None,
            emergency_stop: false,
        });
        assert_eq!(out.send_q, None);
        assert_eq!(
            eng.trim.cur,
            Some(zeros),
            "premise: the trim was taken whole"
        );
    }
    let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    let sent = out.send_q.expect("the next read sends");
    assert!(
        sent_step_deg(&sent, &q_sim) < 0.05,
        "two snaps stepped the sent cranks by {} deg",
        sent_step_deg(&sent, &q_sim)
    );
    assert!(
        max_rate_deg(&eng.enc.qd) < 1.0,
        "the encoder rate read {} deg/s",
        max_rate_deg(&eng.enc.qd)
    );
    assert!(
        max_rate_deg(&eng.raw_vel) < 1.0,
        "the raw velocity read {} deg/s",
        max_rate_deg(&eng.raw_vel)
    );
}

#[test]
fn two_reads_after_a_snap_keep_the_true_rate_and_step_no_crank() {
    let (mut eng, mut t, mut seq, q_sim, _cal) = frozen_short_of_the_zeros(2.0);
    let first = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    let sent1 = first.send_q.expect("the snap tick sends");
    let second = aged_tick(&mut eng, &mut t, &mut seq, sent1);
    let sent2 = second.send_q.expect("the second read sends");
    assert!(
        sent_step_deg(&sent2, &sent1) < 0.05,
        "the second read stepped the sent cranks by {} deg",
        sent_step_deg(&sent2, &sent1)
    );
    assert!(
        max_rate_deg(&eng.enc.qd) < 1.0,
        "the second read's encoder rate read {} deg/s",
        max_rate_deg(&eng.enc.qd)
    );
}

#[test]
fn new_zeros_while_pose_is_lost_and_still_unplaceable_step_no_crank() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let (mut t, mut seq, _q) = bring_on(&mut eng, q0);
    // Legs 0 and 1 walk apart a little each tick, drives off, until the cranks place nowhere.
    let mut qp = q0;
    for k in 1..=40 {
        qp[0] = q0[0] + 0.05 * f64::from(k);
        qp[1] = q0[1] - 0.05 * f64::from(k);
        t += DT;
        seq += 1;
        eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(StatusSnapshot {
                seq,
                board_state: BoardState::Off,
                drives: [DriveState::Off; AXES],
                clearable: true,
                now_s: t,
                off_s: 0.0,
                t_s: [t - READ_AGE_S; AXES],
                q_rad: qp,
                qok: QOK_ALL,
                tgt: seq,
                ack: seq,
                cfg: 1,
                fw: 1,
                back_mask: None,
            }),
            emergency_stop: false,
        });
    }
    assert!(eng.lost_pose, "premise: the pose is lost");
    let mut prev_sent = q0;
    for _ in 0..2 {
        let out = aged_tick(&mut eng, &mut t, &mut seq, qp);
        assert_eq!(out.tripped, None, "the on ticks tripped: {:?}", out.tripped);
        if let Some(s) = out.send_q {
            prev_sent = s;
        }
    }
    let cal = [1.0; AXES];
    assert!(eng.apply_cmd(EngineCmd::SetCalZero(Some(cal))));
    let out = aged_tick(&mut eng, &mut t, &mut seq, qp);
    assert_eq!(eng.trim.cur, Some(cal), "premise: the trim was taken whole");
    assert_eq!(out.tripped, None, "the snap tripped: {:?}", out.tripped);
    let sent = out.send_q.expect("the lost tick still sends its hold");
    assert!(
        sent_step_deg(&sent, &prev_sent) < 0.05,
        "the snap stepped the sent cranks by {} deg",
        sent_step_deg(&sent, &prev_sent)
    );
}

#[test]
fn a_trim_drop_then_invalidate_leaves_the_encoder_rate_true() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur0 = [0.1f64.to_radians(); AXES];
    let cal = [1.5; AXES];
    let check: [f64; AXES] = core::array::from_fn(|i| q0[i] - 2.0 * cur0[i] + cal[i]);
    assert!(
        ik.forward(
            &check,
            &ZERO_POSE,
            crate::machine::stewart::kin::DEFAULT_FK_TOL,
            crate::machine::stewart::kin::DEFAULT_FK_ITERS
        )
        .is_err(),
        "premise: sent + target must be FK-unsolvable"
    );
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    eng.trim.cal = Some(cur0);
    let (mut t, mut seq, q_sim) = bring_on(&mut eng, q0);
    eng.trim.cal = Some(cal);
    let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    let sent = out.send_q.expect("the drop tick sends");
    eng.invalidate_motion(Abandon::LinkInterrupted);
    let out = aged_tick(&mut eng, &mut t, &mut seq, sent);
    assert!(
        max_rate_deg(&eng.enc.qd) < 1.0,
        "after the drop the encoder rate read {} deg/s",
        max_rate_deg(&eng.enc.qd)
    );
    let after = out.send_q.expect("the follow tick sends");
    assert!(
        sent_step_deg(&after, &sent) < 0.05,
        "the follow stepped the sent cranks by {} deg",
        sent_step_deg(&after, &sent)
    );
}

#[test]
fn a_trim_drop_while_braking_steps_no_crank_on_the_next_tick() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur0 = [2.0f64.to_radians(); AXES];
    let cal = [1.5; AXES];
    let check: [f64; AXES] = core::array::from_fn(|i| q0[i] - 2.0 * cur0[i] + cal[i]);
    assert!(
        ik.forward(
            &check,
            &ZERO_POSE,
            crate::machine::stewart::kin::DEFAULT_FK_TOL,
            crate::machine::stewart::kin::DEFAULT_FK_ITERS
        )
        .is_err(),
        "premise: sent + target must be FK-unsolvable"
    );
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    eng.trim.cal = Some(cur0);
    let (mut t, mut seq, _q) = bring_on(&mut eng, q0);
    eng.trim.cal = Some(cal);
    let cur = eng.trim.cur.expect("premise: the trim is live");
    let q_sim: [f64; AXES] = core::array::from_fn(|i| q0[i] - cur[i]);
    eng.mode = ControlMode::CrankBrake {
        q0: eng.q,
        v0: [0.01; AXES],
        t0: t,
        dur: [0.4; AXES],
    };
    let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    assert_eq!(eng.trim_drops(), 1, "premise: the trim dropped");
    let sent = out.send_q.expect("the drop tick sends");
    let out = aged_tick(&mut eng, &mut t, &mut seq, sent);
    let after = out.send_q.expect("the next brake tick sends");
    assert!(
        sent_step_deg(&after, &sent) < 0.05,
        "the brake stepped the sent cranks by {} deg after the drop",
        sent_step_deg(&after, &sent)
    );
}

#[test]
fn a_trim_drop_while_crank_holding_steps_no_crank_on_the_next_tick() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur0 = [2.0f64.to_radians(); AXES];
    let cal = [1.5; AXES];
    let check: [f64; AXES] = core::array::from_fn(|i| q0[i] - 2.0 * cur0[i] + cal[i]);
    assert!(
        ik.forward(
            &check,
            &ZERO_POSE,
            crate::machine::stewart::kin::DEFAULT_FK_TOL,
            crate::machine::stewart::kin::DEFAULT_FK_ITERS
        )
        .is_err(),
        "premise: sent + target must be FK-unsolvable"
    );
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    eng.trim.cal = Some(cur0);
    let (mut t, mut seq, q_sim) = bring_on(&mut eng, q0);
    eng.trim.cal = Some(cal);
    eng.mode = ControlMode::CrankHold { q: eng.q };
    let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    assert_eq!(eng.trim_drops(), 1, "premise: the trim dropped");
    let sent = out.send_q.expect("the drop tick sends");
    let out = aged_tick(&mut eng, &mut t, &mut seq, sent);
    let after = out.send_q.expect("the next hold tick sends");
    assert!(
        sent_step_deg(&after, &sent) < 0.05,
        "the hold stepped the sent cranks by {} deg after the drop",
        sent_step_deg(&after, &sent)
    );
}

#[test]
fn a_crank_that_moved_before_the_snap_is_carried_by_its_own_rate() {
    let (mut eng, mut t, mut seq, mut q_sim, _cal) = frozen_short_of_the_zeros(2.0);
    let prev = q_sim;
    q_sim[1] += 0.2f64.to_radians();
    let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    let sent = out.send_q.expect("the snap tick sends");
    let moved_deg = (sent[1] - prev[1]).abs().to_degrees();
    assert!(
        moved_deg > 0.35,
        "leg 1 moved {moved_deg} deg: its own rate over the read age was not carried"
    );
    for i in [0, 2, 3, 4, 5] {
        let step_deg = (sent[i] - prev[i]).abs().to_degrees();
        assert!(step_deg < 0.05, "leg {i} stepped {step_deg} deg");
    }
}
