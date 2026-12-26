//! A trim taken whole while the drives are on is not motion (#2048): its step must not be read as a
//! crank speed by the encoder rate, or the Hold after the invalidation is put off by the step times
//! the age of the read over the time between reads.
#[cfg(test)]
use super::super::*;
use super::common::*;
use crate::engine::Abandon;
use crate::wire::{BoardState, DriveState, QOK_ALL};

/// Reads are 2 ms old, as in the issue's evidence run.
const READ_AGE_S: f64 = 0.002;

fn aged_status(seq: u16, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: BoardState::On,
        drives: [DriveState::On; LEGS],
        clearable: true,
        now_s: t,
        off_s: 0.0,
        t_s: [t - READ_AGE_S; LEGS],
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
    q_sim: [f64; LEGS],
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
) -> (ControlEngine, f64, u16, [f64; LEGS], [f64; LEGS]) {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q0);
    let cal = [zeros_deg.to_radians(); LEGS];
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
        let step_deg = (0..LEGS)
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
    let out = aged_tick(&mut eng, &mut t, &mut seq, q_sim);
    let sent = out.send_q.expect("the next read sends");
    let step_deg = (0..LEGS)
        .map(|i| (sent[i] - q_sim[i]).abs().to_degrees())
        .fold(0.0, f64::max);
    assert!(
        step_deg < 0.05,
        "the sent cranks stepped {step_deg} deg on the read after the snap"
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
