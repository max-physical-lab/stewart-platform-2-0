//! Hold/Stop mid-trajectory brakes in crank space instead of freezing the command (#1684):
//! after the brake the engine holds at rest and takes a new trajectory with no person between.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used)]

mod common;

use common::symmetric_ik;
use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::engine::{
    ControlEngine, EngineCmd, ModeKind, StatusSnapshot, TickInput, spline_curvature,
};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

fn make_status(seq: u16, state: BoardState, t: f64, q: [f64; AXES]) -> StatusSnapshot {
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

fn bring_on(eng: &mut ControlEngine, q0: [f64; AXES], t: &mut f64, dt: f64) -> [f64; AXES] {
    for k in 0..5u16 {
        *t += dt;
        eng.step(TickInput {
            t: *t,
            link_t: *t,
            link_up: true,
            status: Some(make_status(k, BoardState::Off, *t, q0)),
            emergency_stop: false,
        });
    }
    let mut q_sim = q0;
    for k in 5..12u16 {
        *t += dt;
        let out = eng.step(TickInput {
            t: *t,
            link_t: *t,
            link_up: true,
            status: Some(make_status(k, BoardState::On, *t, q_sim)),
            emergency_stop: false,
        });
        assert!(out.tripped.is_none());
        q_sim = out.send_q.unwrap();
    }
    q_sim
}

/// A smoothstep along z from `z0` to `z1` over `dur_s`, stored at 5 ms: the shape a host `move` plan has.
fn z_trajectory(z0: f64, z1: f64, dur_s: f64) -> (Vec<[f64; AXES]>, f64) {
    let dt = 0.005;
    let n = (dur_s / dt).round() as usize + 1;
    let poses = (0..n)
        .map(|k| {
            let u = (k as f64 * dt / dur_s).min(1.0);
            [
                0.0,
                0.0,
                z0 + (z1 - z0) * (u * u * (3.0 - 2.0 * u)),
                0.0,
                0.0,
                0.0,
            ]
        })
        .collect();
    (poses, dt)
}

/// Hold/Stop mid-trajectory must brake from the commanded velocity, not freeze it in one tick: a freeze
/// reads v/dt on the accel guard (the 2026-12-21 REAL trip: 40219 deg/s^2 at a commanded 50 deg/s when the
/// idle park gave way, #1684). After the brake the engine holds at rest and takes a new trajectory with no
/// person in between.
fn hold_mid_trajectory_brakes_without_tripping(stop: bool) {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    let (poses, store_dt) = z_trajectory(0.0, 80.0, 1.0);
    assert!(
        eng.traj
            .load(1, store_dt, &poses, &spline_curvature(&poses))
    );
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory {
        id: eng.traj.id(),
        start_t: t
    }));
    let mut seq = 100u16;
    let mut last_q = q_sim;
    let mut speed_deg_s = 0.0f64;
    for _ in 0..240 {
        t += dt;
        seq += 1;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(seq, BoardState::On, t, q_sim)),
            emergency_stop: false,
        });
        assert!(
            out.tripped.is_none(),
            "tripped during the move: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        speed_deg_s = (0..AXES)
            .map(|i| ((q_sim[i] - last_q[i]) / dt).to_degrees().abs())
            .fold(0.0, f64::max);
        last_q = q_sim;
    }
    assert_eq!(eng.mode.kind(), ModeKind::Trajectory);
    assert!(
        speed_deg_s > 20.0,
        "premise: mid-move at {speed_deg_s:.1} deg/s, too slow to trip a freeze"
    );
    let at_hold = q_sim;

    let cmd = if stop {
        EngineCmd::Stop
    } else {
        EngineCmd::Hold
    };
    assert!(eng.apply_cmd(cmd));
    let mut moved_after = 0.0f64;
    let (mut last, mut prev_last) = (q_sim, q_sim);
    for k in 0..400 {
        t += dt;
        seq += 1;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(seq, BoardState::On, t, q_sim)),
            emergency_stop: false,
        });
        assert!(
            out.tripped.is_none(),
            "the commanded stop tripped the guard at tick {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        if k < 3 {
            moved_after = moved_after.max(
                (0..AXES)
                    .map(|i| (q_sim[i] - at_hold[i]).abs())
                    .fold(0.0, f64::max)
                    .to_degrees(),
            );
        }
        prev_last = last;
        last = q_sim;
    }
    assert!(
        moved_after > 0.05,
        "the command froze at the stop instead of braking on: moved {moved_after:.4} deg in 3 ticks"
    );
    assert_eq!(eng.mode.kind(), ModeKind::Hold);
    assert!(
        (0..AXES).all(|i| (last[i] - prev_last[i]).abs() < 1e-12),
        "not at rest after the brake"
    );

    // Recovery without a person: a new trajectory from where the brake stopped, taken at once.
    let z_stop = eng.setpoint[2];
    let (poses, store_dt) = z_trajectory(z_stop, z_stop + 10.0, 0.8);
    assert!(
        eng.traj
            .load(2, store_dt, &poses, &spline_curvature(&poses))
    );
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory {
        id: eng.traj.id(),
        start_t: t
    }));
    for _ in 0..200 {
        t += dt;
        seq += 1;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(seq, BoardState::On, t, q_sim)),
            emergency_stop: false,
        });
        assert!(
            out.tripped.is_none(),
            "tripped on the recovery move: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert_eq!(eng.mode.kind(), ModeKind::Trajectory);
}

#[test]
fn hold_during_a_trajectory_brakes_without_tripping() {
    hold_mid_trajectory_brakes_without_tripping(false);
}

#[test]
fn stop_during_a_trajectory_brakes_without_tripping() {
    hold_mid_trajectory_brakes_without_tripping(true);
}
