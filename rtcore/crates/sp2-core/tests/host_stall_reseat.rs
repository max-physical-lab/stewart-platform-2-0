//! Host stall at engine level (#1199, E1): a loop clock that jumps by `FW_USB_QUIET_S` or more abandons the
//! trajectory and re-seats the setpoint to the last measured sample, with no extrapolation over the stall.
//!
//! Scenario: 800 Hz, 240 ticks into a 0.66 s Move ramp (z 0 to 6 mm), then a stall. The status the engine holds
//! is the pre-stall one (the daemon's first tick after a SIGSTOP), so the board pose stays at that sample.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::{PI, TAU};

use sp2_core::LEGS;
use sp2_core::engine::*;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

const DT: f64 = 1.0 / 800.0;
const RAMP_TICKS: usize = 528;
const PRE_STALL_TICKS: usize = 240;

fn symmetric_ik() -> CrankIK {
    let center = [0.0, 0.0, 180.0];
    let r_base = 135.0;
    let r_plate = 110.0;
    let crank = 80.0;
    let mut legs = [LegGeom {
        upper: [0.0; 3],
        pivot: [0.0; 3],
        e1: [1.0, 0.0, 0.0],
        e2: [0.0, 0.0, 1.0],
        w: [0.0, 1.0, 0.0],
        c: crank,
        rod: 180.0,
    }; LEGS];

    for (i, slot) in legs.iter_mut().enumerate() {
        let pair = (i / 2) as f64;
        let sign = if i % 2 == 0 { 1.0 } else { -1.0 };
        let base_ang = pair * (TAU / 3.0) + sign * 0.25;
        let plate_ang = pair * (TAU / 3.0) + sign * 0.18;
        let pivot = [r_base * base_ang.cos(), r_base * base_ang.sin(), 0.0];
        let upper = [r_plate * plate_ang.cos(), r_plate * plate_ang.sin(), 180.0];
        let radial = [base_ang.cos(), base_ang.sin(), 0.0];
        let tang = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
        let lower = [
            pivot[0] + crank * tang[0],
            pivot[1] + crank * tang[1],
            pivot[2],
        ];
        let rod = ((upper[0] - lower[0]).powi(2)
            + (upper[1] - lower[1]).powi(2)
            + (upper[2] - lower[2]).powi(2))
        .sqrt();
        *slot = LegGeom {
            upper,
            pivot,
            e1: tang,
            e2: [0.0, 0.0, 1.0],
            w: [radial[0], radial[1], 0.0],
            c: crank,
            rod,
        };
    }
    CrankIK::new(center, legs)
}

fn make_status(seq: u16, state: BoardState, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [if state == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        }; LEGS],
        clearable: false,
        now_s: t,
        off_s: 0.0,
        t_s: [t; LEGS],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: 0,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

fn tick(
    eng: &mut ControlEngine,
    t: f64,
    status: Option<StatusSnapshot>,
    link_up: bool,
) -> TickOutput {
    eng.step(TickInput {
        t,
        link_up,
        status,
        emergency_stop: false,
    })
}

fn bring_on(eng: &mut ControlEngine, q0: [f64; LEGS], t: &mut f64) -> [f64; LEGS] {
    let mut q_sim = q0;
    for k in 0..4u16 {
        *t += DT;
        let state = if k < 2 {
            BoardState::Off
        } else {
            BoardState::On
        };
        let out = tick(eng, *t, Some(make_status(k, state, *t, q_sim)), true);
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }
    assert_eq!(eng.state, MachineState::On);
    q_sim
}

fn max_leg(v: &[f64; LEGS]) -> f64 {
    v.iter().fold(0.0_f64, |m, x| m.max(x.abs()))
}

fn diff(a: &[f64; LEGS], b: &[f64; LEGS]) -> [f64; LEGS] {
    std::array::from_fn(|i| a[i] - b[i])
}

/// The engine on the ramp after `PRE_STALL_TICKS` ticks, with what it was last fed.
struct Ramp {
    eng: ControlEngine,
    /// Time of the last pre-stall tick.
    t: f64,
    /// Sequence number of the last pre-stall status; the stall reuses it.
    status_seq: u16,
    /// The measured pose the engine was fed on the last pre-stall tick.
    pose: [f64; LEGS],
    /// The command of the last pre-stall tick.
    cmd: [f64; LEGS],
    /// The largest commanded step per tick before the stall (rad, max leg).
    step: f64,
    /// Sequence number for the next fresh status.
    seq: u16,
    /// The trajectory endpoint.
    q_end: [f64; LEGS],
}

fn ramp() -> Ramp {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let q_end = ik
        .solve(&[0.0, 0.0, 6.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096);
    let samples: Vec<[f64; LEGS]> = (0..=RAMP_TICKS)
        .map(|k| {
            let s = k as f64 / RAMP_TICKS as f64;
            [0.0, 0.0, 3.0 * (1.0 - (PI * s).cos()), 0.0, 0.0, 0.0]
        })
        .collect();
    assert!(eng.traj.load(42, DT, &samples));
    let mut t = 0.0;
    let mut pose = bring_on(&mut eng, q0, &mut t);
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t + DT }));

    let mut seq: u16 = 100;
    let mut fed = pose;
    let mut cmd = pose;
    let mut step = 0.0_f64;
    let mut status_seq = seq;
    for _ in 0..PRE_STALL_TICKS {
        t += DT;
        fed = pose;
        status_seq = seq;
        let out = tick(
            &mut eng,
            t,
            Some(make_status(seq, BoardState::On, t, fed)),
            true,
        );
        step = step.max(max_leg(&diff(&out.q_cmd, &cmd)));
        cmd = out.q_cmd;
        seq = seq.wrapping_add(1);
        if let Some(q) = out.send_q {
            pose = q;
        }
    }
    Ramp {
        eng,
        t,
        status_seq,
        pose: fed,
        cmd,
        step,
        seq,
        q_end,
    }
}

/// The first tick `stall` seconds after the last pre-stall one: the loop clock jumped, the status is the old one.
fn stall_tick(r: &mut Ramp, stall: f64) -> TickOutput {
    let status = make_status(r.status_seq, BoardState::On, r.t, r.pose);
    tick(&mut r.eng, r.t + stall, Some(status), true)
}

/// A link-up tick with a fresh status at the measured pose.
fn fresh_tick(r: &mut Ramp, t: f64) -> TickOutput {
    let status = make_status(r.seq, BoardState::On, t, r.pose);
    r.seq = r.seq.wrapping_add(1);
    tick(&mut r.eng, t, Some(status), true)
}

#[test]
fn stall_on_a_live_link_reseats_to_the_last_sample() {
    let mut r = ramp();
    let gap = stall_tick(&mut r, 1.0);
    // The gap tick commands the last measured sample, not the trajectory endpoint.
    assert!(max_leg(&diff(&gap.q_cmd, &r.pose)) < 1e-9);
    assert!(max_leg(&diff(&gap.q_cmd, &r.q_end)) > 0.01);
    // At most one commanded tick (the sample lags the command by one tick), plus 10 %.
    let jump = max_leg(&diff(&gap.q_cmd, &r.cmd));
    assert!(
        jump <= 1.1 * r.step,
        "re-seat step {jump:e} rad exceeds one commanded tick {:e} rad",
        r.step
    );
    // Held at the sample for the rest of the stall, link up.
    let mut now = r.t + 1.0;
    for _ in 0..200 {
        now += DT;
        let out = fresh_tick(&mut r, now);
        assert!(max_leg(&diff(&out.q_cmd, &r.pose)) < 1e-6);
        assert!(out.send_q.is_some());
    }
}

#[test]
fn stall_with_a_link_drop_does_not_reverse() {
    let mut r = ramp();
    let gap = stall_tick(&mut r, 1.0);
    let t_drop = r.t + 1.0 + DT;
    let down = tick(&mut r.eng, t_drop, None, false);
    assert!(down.send_q.is_none());
    let back = fresh_tick(&mut r, t_drop + DT);
    // The reconnect sends the sample the gap tick already sent: no reversal toward the measured pose.
    assert!(max_leg(&diff(&back.q_cmd, &gap.q_cmd)) <= 1.1 * r.step);
    assert!(max_leg(&diff(&back.q_cmd, &r.pose)) < 1e-6);
}

#[test]
fn a_stall_under_the_threshold_keeps_the_trajectory() {
    const UNDER_S: f64 = 0.24;
    const _: () = assert!(UNDER_S < FW_USB_QUIET_S);
    let mut r = ramp();
    let gap = stall_tick(&mut r, UNDER_S);
    // Under the threshold nothing is abandoned: the trajectory carries on from its own clock.
    assert!(matches!(r.eng.mode, ControlMode::Trajectory { .. }));
    assert!(gap.send_q.is_some());
    assert!(max_leg(&diff(&gap.q_cmd, &r.pose)) > 0.01);
}
