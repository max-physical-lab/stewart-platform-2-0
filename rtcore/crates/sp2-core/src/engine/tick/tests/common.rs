#[cfg(all(test, machine = "stewart"))]
use std::f64::consts::TAU;

use super::super::*;
use crate::machine::stewart::kin::{CrankIK, LegGeom};
use crate::wire::{BoardState, DriveState};

pub(super) const DT: f64 = 1.0 / 800.0;

pub(super) fn symmetric_ik() -> CrankIK {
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
    }; AXES];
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

pub(super) fn status(seq: u16, state: BoardState, t: f64, q: [f64; AXES]) -> StatusSnapshot {
    let d = match state {
        BoardState::On => DriveState::On,
        _ => DriveState::Off,
    };
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [d; AXES],
        clearable: true,
        now_s: t,
        off_s: 0.0,
        t_s: [t; AXES],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: seq,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

pub(super) fn tick(
    eng: &mut ControlEngine,
    t: &mut f64,
    seq: &mut u16,
    state: BoardState,
    q_sim: [f64; AXES],
) -> TickOutput {
    *t += DT;
    *seq += 1;
    eng.step(TickInput {
        t: *t,
        link_t: *t,
        link_up: true,
        status: Some(status(*seq, state, *t, q_sim)),
        emergency_stop: false,
    })
}

/// Drives off five ticks, then on seven: the engine follows truth, then commands it.
pub(super) fn bring_on(eng: &mut ControlEngine, q0: [f64; AXES]) -> (f64, u16, [f64; AXES]) {
    let (mut t, mut seq) = (0.0f64, 0u16);
    for _ in 0..5 {
        tick(eng, &mut t, &mut seq, BoardState::Off, q0);
    }
    let mut q_sim = q0;
    for _ in 0..7 {
        let out = tick(eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(out.tripped.is_none(), "bring-on tripped: {:?}", out.tripped);
        q_sim = out.send_q.unwrap();
    }
    (t, seq, q_sim)
}

/// The top of the +z reach from the zero pose (binary search on IK solvability).
pub(super) fn z_edge(ik: &CrankIK) -> f64 {
    let (mut lo, mut hi) = (0.0f64, 300.0f64);
    for _ in 0..50 {
        let mid = 0.5 * (lo + hi);
        if ik
            .solve(&[0.0, 0.0, mid, 0.0, 0.0, 0.0], None, None)
            .is_ok()
        {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    lo
}

/// Puts the engine on with the encoders at `q0`, then clears the sent/accel/switch
/// state: the state a crafted `CrankBrake` starts from, its first tick judged fresh
/// against `q0` (a teleport of the encoder feed would judge a relabel instead).
/// The FK guess is rewound to the zero pose and the far-seed throttle released, so
/// the brake's FK sees the same stale guess a mid-trajectory brake can have.
pub(super) fn on_at(eng: &mut ControlEngine, q0: [f64; AXES]) -> (f64, u16, [f64; AXES]) {
    let (t, seq, q_sim) = bring_on(eng, q0);
    eng.q = q0;
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    eng.machine.fk_guess = ZERO_POSE;
    eng.machine.far_t = f64::NEG_INFINITY;
    (t, seq, q_sim)
}

/// Cranks two 5 mm steps past the +z FK edge: no pose solves them.
pub(super) fn past_edge_cranks(ik: &CrankIK) -> [f64; AXES] {
    let edge = z_edge(ik);
    let q_edge = ik
        .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    core::array::from_fn(|i| q_edge[i] + (q_edge[i] - q_m5[i]) * 2.0)
}

/// Runs a crafted brake from the zero pose's cranks to `q_end` (past the FK edge) to its
/// `CrankHold` end: the held cranks have no pose, `setpoint` is the last solvable pose.
pub(super) fn brake_to_crank_hold_without_pose(
    eng: &mut ControlEngine,
    q_end: [f64; AXES],
) -> (f64, u16, [f64; AXES]) {
    let q_zero = eng.ik.solve(&ZERO_POSE, None, None).unwrap();
    let disp_deg = (0..AXES)
        .map(|i| (q_end[i] - q_zero[i]).abs().to_degrees())
        .fold(0.0, f64::max);
    let dur = (2.0 * disp_deg / 2500.0).sqrt();
    let v0: [f64; AXES] = core::array::from_fn(|i| (q_end[i] - q_zero[i]) * 2.0 / dur);
    assert!(
        v0.iter()
            .map(|v| v.abs().to_degrees() / dur)
            .fold(0.0, f64::max)
            < 4000.0,
        "premise: the crafted brake must itself stay under the guard"
    );
    let (mut t, mut seq, mut q_sim) = on_at(eng, q_zero);
    let t0 = t;
    eng.mode = ControlMode::CrankBrake {
        q0: q_zero,
        v0,
        t0,
        dur: [dur; AXES],
    };
    for _ in 0..((dur / DT).ceil() as u32 + 5) {
        let out = tick(eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "crafted brake tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
            break;
        }
    }
    assert!(
        matches!(eng.mode, ControlMode::CrankHold { .. }) && eng.unreachable,
        "premise: the brake must end holding cranks with no pose"
    );
    (t, seq, q_sim)
}

/// The largest per-tick second difference in `hist`, in deg/s²: the accel guard's reading.
pub(super) fn max_accel_deg(hist: &[[f64; AXES]]) -> f64 {
    hist.windows(3)
        .map(|w| {
            (0..AXES)
                .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                .fold(0.0, f64::max)
                .to_degrees()
        })
        .fold(0.0, f64::max)
}

/// Stages a two-sample trajectory through `p0`, `p1` (equal: a still first point).
pub(super) fn stage_still_trajectory(eng: &mut ControlEngine, id: u64, p0: [f64; AXES]) {
    let poses = [p0, p0];
    assert!(
        eng.traj
            .load(id, DT, &poses, &crate::engine::spline_curvature(&poses))
    );
}
