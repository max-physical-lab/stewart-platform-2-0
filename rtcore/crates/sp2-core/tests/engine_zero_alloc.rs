//! Exhaustive state-machine, safety-trip, and ZERO-ALLOCATION hot-path tests
//! for `sp2_core::engine::ControlEngine`.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::alloc::{GlobalAlloc, Layout, System};
use std::f64::consts::TAU;
use std::sync::atomic::{AtomicUsize, Ordering};

use sp2_core::LEGS;
use sp2_core::engine::*;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::safety::GuardTrip;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

struct CountingAlloc;

static ALLOC_COUNT: AtomicUsize = AtomicUsize::new(0);

#[global_allocator]
static GLOBAL: CountingAlloc = CountingAlloc;

// SAFETY: delegates directly to the system allocator after bumping a relaxed counter.
unsafe impl GlobalAlloc for CountingAlloc {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        ALLOC_COUNT.fetch_add(1, Ordering::Relaxed);
        unsafe { System.alloc(layout) }
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe { System.dealloc(ptr, layout) }
    }
}

/// Build a symmetric 6-RUS Stewart platform geometry (similar scale to 2.0).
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
        let w = [radial[0], radial[1], 0.0];
        let e1 = tang;
        let e2 = [0.0, 0.0, 1.0];
        let lower = [
            pivot[0] + crank * e1[0],
            pivot[1] + crank * e1[1],
            pivot[2] + crank * e1[2],
        ];
        let rod = ((upper[0] - lower[0]).powi(2)
            + (upper[1] - lower[1]).powi(2)
            + (upper[2] - lower[2]).powi(2))
        .sqrt();
        *slot = LegGeom {
            upper,
            pivot,
            e1,
            e2,
            w,
            c: crank,
            rod,
        };
    }
    CrankIK::new(center, legs)
}

fn make_status(seq: u16, state: BoardState, t: f64, q: [f64; LEGS], qok: u8) -> StatusSnapshot {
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
        qok,
        tgt: seq,
        ack: 0,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

#[test]
fn hot_path_80000_ticks_performs_zero_heap_allocations() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096);

    // Pre-load a smooth 2-second sinusoidal z-trajectory (1600 samples at 800 Hz).
    let dt = 1.0 / 800.0;
    let samples: Vec<[f64; LEGS]> = (0..1600)
        .map(|k| {
            let phase = (k as f64 / 1599.0) * TAU;
            let z = 5.0 * (1.0 - phase.cos()) * 0.5;
            [0.0, 0.0, z, 0.0, 0.0, 0.0]
        })
        .collect();
    assert!(eng.traj.load(42, dt, &samples));

    // Warm up through Off -> On transition before enabling allocation counter.
    let mut q_sim = q0;
    let mut t = 0.0;
    for k in 0..4u16 {
        t += dt;
        let state = if k < 2 {
            BoardState::Off
        } else {
            BoardState::On
        };
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(k, state, t, q_sim, QOK_ALL)),
            emergency_stop: false,
        });
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }
    assert_eq!(eng.state, MachineState::On);
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t + dt }));

    let before = ALLOC_COUNT.load(Ordering::SeqCst);
    for k in 0..80_000u64 {
        t += dt;
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(
                (k & 0xFFFF) as u16,
                BoardState::On,
                t,
                q_sim,
                QOK_ALL,
            )),
            emergency_stop: false,
        });
        assert_eq!(out.state, MachineState::On);
        assert!(out.tripped.is_none());
        assert!(!out.power_stop);
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }
    let after = ALLOC_COUNT.load(Ordering::SeqCst);
    assert_eq!(
        after - before,
        0,
        "800 Hz hot path allocated {} times across 80,000 ticks",
        after - before
    );
}

#[test]
fn pose_stream_expires_to_hold_and_emergency_stop_brakes_immediately() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 64);
    let dt = 1.0 / 800.0;
    let mut q_sim = q0;
    let mut t = 0.0;

    for k in 0..3u16 {
        t += dt;
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(k, BoardState::On, t, q_sim, QOK_ALL)),
            emergency_stop: false,
        });
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }

    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        pose: ZERO_POSE,
        expires_at: t + 0.01,
    }));
    // Advance past expiry.
    let mut last_out = None;
    for k in 0..16u16 {
        t += dt;
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(10 + k, BoardState::On, t, q_sim, QOK_ALL)),
            emergency_stop: false,
        });
        if let Some(q) = out.send_q {
            q_sim = q;
        }
        last_out = Some(out);
    }
    let out = last_out.unwrap();
    assert_eq!(out.mode_kind, ModeKind::Hold);
    assert!(out.stream_expired);

    // Emergency stop immediately cuts send_q, emits power_stop, freezes trim.
    t += dt;
    let estop = eng.step(TickInput {
        t,
        link_up: true,
        status: Some(make_status(99, BoardState::On, t, q_sim, QOK_ALL)),
        emergency_stop: true,
    });
    assert!(estop.power_stop);
    assert!(estop.send_q.is_none());
    assert_eq!(estop.state, MachineState::Stopped);
    assert!(eng.is_trim_frozen());
}

#[test]
fn accel_guard_trip_stops_machine_and_suppresses_target() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 64);
    let dt = 1.0 / 800.0;
    let mut q_sim = q0;
    let mut t = 0.0;

    for k in 0..5u16 {
        t += dt;
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(k, BoardState::On, t, q_sim, QOK_ALL)),
            emergency_stop: false,
        });
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }

    // Command a sudden 0.5 deg crank step in one 1.25 ms tick (> 300,000 deg/s^2).
    let mut bad_q = q_sim;
    bad_q[0] += 0.5f64.to_radians();
    assert!(eng.apply_cmd(EngineCmd::SetCrankTarget {
        q: bad_q,
        expires_at: t + 0.1,
    }));
    t += dt;
    let tripped = eng.step(TickInput {
        t,
        link_up: true,
        status: Some(make_status(20, BoardState::On, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert!(tripped.power_stop);
    assert!(tripped.send_q.is_none());
    assert_eq!(tripped.state, MachineState::Stopped);
    assert!(matches!(
        tripped.tripped,
        Some(GuardTrip::Accel { leg: 0, .. })
    ));
}
