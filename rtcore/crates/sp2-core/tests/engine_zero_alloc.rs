//! Exhaustive state-machine, safety-trip, and ZERO-ALLOCATION hot-path tests
//! for `sp2_core::engine::ControlEngine`.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;
use std::f64::consts::TAU;
use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};

use sp2_core::LEGS;
use sp2_core::engine::*;
use sp2_core::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LashIK, LegGeom, ZERO_POSE};
use sp2_core::safety::GuardTrip;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

struct CountingAlloc;

thread_local! {
    // Only the thread that runs the hot path counts. The harness allocates on its own threads while this test measures
    // (it starts and reports the other tests); those allocations are not the engine's.
    static COUNTING: Cell<bool> = const { Cell::new(false) };
}
static ALLOC_COUNT: AtomicUsize = AtomicUsize::new(0);
static TEST_SERIAL: Mutex<()> = Mutex::new(());

#[global_allocator]
static GLOBAL: CountingAlloc = CountingAlloc;

// SAFETY: delegates directly to System allocator; bumps the counter only on the thread that enabled it.
unsafe impl GlobalAlloc for CountingAlloc {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        if COUNTING.try_with(|c| c.get()).unwrap_or(false) {
            ALLOC_COUNT.fetch_add(1, Ordering::Relaxed);
        }
        unsafe { System.alloc(layout) }
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe { System.dealloc(ptr, layout) }
    }
}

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

fn bring_on(eng: &mut ControlEngine, q0: [f64; LEGS], t: &mut f64, dt: f64) -> [f64; LEGS] {
    let mut q_sim = q0;
    for k in 0..4u16 {
        *t += dt;
        let state = if k < 2 {
            BoardState::Off
        } else {
            BoardState::On
        };
        let out = eng.step(TickInput {
            t: *t,
            link_t: *t,
            link_up: true,
            status: Some(make_status(k, state, *t, q_sim, QOK_ALL)),
            emergency_stop: false,
        });
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }
    assert_eq!(eng.state, MachineState::On);
    q_sim
}

#[test]
fn hot_path_80000_ticks_with_lash_trim_and_lost_pose_zero_alloc() {
    let _guard = TEST_SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let ik = symmetric_ik();
    let lash = LashIK::new(ik, [0.002; LEGS]);
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, Some(lash), 800.0, 4096);

    let dt = 1.0 / 800.0;
    assert!(eng.apply_cmd(EngineCmd::SetCalZero(Some([0.001; LEGS]))));

    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);
    // The trajectory starts at the held setpoint, as a host plan does: with the cal and
    // lash trim live, the raw cranks the engine holds are the fed reads plus the trim, so
    // a first point at the zero pose would step the sent command by the trim.
    let start = eng.setpoint;
    let samples: Vec<[f64; LEGS]> = (0..1600)
        .map(|k| {
            let phase = (k as f64 / 1599.0) * TAU;
            let z = 5.0 * (1.0 - phase.cos()) * 0.5;
            let mut p = start;
            p[2] += z;
            p
        })
        .collect();
    assert!(eng.traj.load(42, dt, &samples, &spline_curvature(&samples)));
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory {
        id: 42,
        start_t: t + dt
    }));

    ALLOC_COUNT.store(0, Ordering::SeqCst);
    COUNTING.with(|c| c.set(true));
    for k in 0..80_000u64 {
        t += dt;
        // Inject 50 ticks of unsolvable encoder reading mid-run to exercise FK error paths too.
        let q_obs = if (79_900..79_950).contains(&k) {
            [3.0; LEGS]
        } else {
            q_sim
        };
        let state = if (79_900..79_950).contains(&k) {
            BoardState::Off
        } else {
            BoardState::On
        };
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status((k & 0xFFFF) as u16, state, t, q_obs, QOK_ALL)),
            emergency_stop: false,
        });
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }
    COUNTING.with(|c| c.set(false));
    let allocs = ALLOC_COUNT.load(Ordering::SeqCst);
    assert_eq!(allocs, 0, "hot path allocated {allocs} times");
}

#[test]
fn halting_holds_the_trip_until_the_next_driven_tick_and_link_drop_invariants() {
    let _guard = TEST_SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 64);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let q_sim = bring_on(&mut eng, q0, &mut t, dt);

    // Trigger AccelGuard trip.
    let mut bad_q = q_sim;
    bad_q[0] += 0.5f64.to_radians();
    hold_at_q(&mut eng, bad_q);
    t += dt;
    let tripped = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(make_status(10, BoardState::On, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert!(tripped.power_stop);
    assert!(tripped.send_q.is_none());
    assert_eq!(tripped.state, MachineState::Stopped);
    assert!(matches!(
        tripped.tripped,
        Some(GuardTrip::Accel { leg: 0, .. })
    ));

    // Packet drop (status=None) MUST NOT clear halting.
    t += dt;
    let drop_pkt = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: None,
        emergency_stop: false,
    });
    assert_eq!(drop_pkt.state, MachineState::Stopped);
    assert!(drop_pkt.send_q.is_none());
    // The trip is not cleared while the board is still On / halting (a packet drop does not clear it).
    assert!(drop_pkt.tripped.is_some());

    // Link drop while halting MUST report Disconnected AND keep halting armed.
    t += dt;
    let link_down = eng.step(TickInput {
        t,
        link_t: t,
        link_up: false,
        status: Some(make_status(11, BoardState::On, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert_eq!(link_down.state, MachineState::Disconnected);
    assert!(link_down.send_q.is_none());
    assert!(link_down.tripped.is_some());

    // Link returns while board still On -> STILL halting, zero TARGET sent.
    t += dt;
    let still_on = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(make_status(12, BoardState::On, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert_eq!(still_on.state, MachineState::Stopped);
    assert!(still_on.send_q.is_none());
    assert!(still_on.tripped.is_some());

    // Board confirms Off -> halting releases, but the latch stays: only the next driven tick (the first on-tick after an Enable) clears it.
    t += dt;
    let off = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(make_status(13, BoardState::Off, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert_eq!(off.state, MachineState::Off);
    assert!(off.tripped.is_some());
}

#[test]
fn qok_fault_resyncs_and_drops_stale_stream_on_recovery() {
    let _guard = TEST_SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 64);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let q_sim = bring_on(&mut eng, q0, &mut t, dt);

    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: ZERO_POSE,
        expires_at: t + 1.0,
    }));
    t += dt;
    let fault = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(make_status(20, BoardState::On, t, q_sim, 0x1F)),
        emergency_stop: false,
    });
    assert_eq!(fault.state, MachineState::Fault);
    assert!(fault.send_q.is_none());

    // Recover qok == QOK_ALL: must re-sync via follow_truth and drop old PoseStream to Hold.
    t += dt;
    let rec = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(make_status(21, BoardState::On, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert_eq!(rec.state, MachineState::On);
    assert_eq!(rec.mode_kind, ModeKind::Hold);
    assert!(rec.resynced >= 2);
}

#[test]
fn non_finite_commands_and_ticks_are_rejected_without_panic() {
    let _guard = TEST_SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, -5.0, 16);
    assert!(eng.rate_hz > 0.0);
    let dt = 1.0 / eng.rate_hz;
    let mut t = 0.0;
    let q_sim = bring_on(&mut eng, q0, &mut t, dt);

    assert!(!eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: ZERO_POSE,
        expires_at: f64::NAN,
    }));
    assert!(!eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: ZERO_POSE,
        expires_at: f64::INFINITY,
    }));
    assert!(!eng.apply_cmd(EngineCmd::StartTrajectory {
        id: 42,
        start_t: f64::NAN
    }));
    assert!(!eng.apply_cmd(EngineCmd::SetCalZero(Some([f64::NAN; LEGS]))));

    let bad_tick = eng.step(TickInput {
        t: f64::NAN,
        link_t: f64::NAN,
        link_up: true,
        status: Some(make_status(50, BoardState::On, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert!(bad_tick.send_q.is_none());
}

#[test]
fn trim_freeze_on_stop_unfreeze_on_motion_and_offline_cal_zero() {
    let _guard = TEST_SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let q_sim = bring_on(&mut eng, q0, &mut t, dt);

    assert!(eng.apply_cmd(EngineCmd::Stop));
    assert!(eng.is_trim_frozen());

    // Transition Off and install new cal zero: must apply cleanly offline (#563).
    t += dt;
    eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(make_status(30, BoardState::Off, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert!(eng.apply_cmd(EngineCmd::SetCalZero(Some([0.005; LEGS]))));
    t += dt;
    eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(make_status(31, BoardState::Off, t, q_sim, QOK_ALL)),
        emergency_stop: false,
    });
    assert_eq!(eng.trim.cur, Some([0.005; LEGS]));

    // Motion command unfreezes trim.
    let _ = bring_on(&mut eng, q_sim, &mut t, dt);
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: ZERO_POSE,
        expires_at: t + 0.1,
    }));
    assert!(!eng.is_trim_frozen());
}

#[test]
fn pose_stream_120hz_staircase_tracks_smoothly_without_tripping_accel_guard() {
    let _guard = TEST_SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 64);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    // Feed 120 Hz staircase steps (every ~7 ticks) up to z=+8 mm, roll=+2 deg.
    for k in 0..400u16 {
        t += dt;
        if k % 7 == 0 {
            let phase = (k as f64 / 400.0) * TAU;
            let pose = [0.0, 0.0, 8.0 * phase.sin(), 2.0 * phase.sin(), 0.0, 0.0];
            assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
                exposure_s: None,
                pose,
                expires_at: t + 0.05,
            }));
        }
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(k, BoardState::On, t, q_sim, QOK_ALL)),
            emergency_stop: false,
        });
        assert!(
            out.tripped.is_none(),
            "120 Hz staircase tripped guard at tick {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }

    // Stop sending targets -> must brake smoothly to Hold without tripping.
    for k in 0..120u16 {
        t += dt;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(500 + k, BoardState::On, t, q_sim, QOK_ALL)),
            emergency_stop: false,
        });
        assert!(
            out.tripped.is_none(),
            "expiry brake tripped at tick {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert_eq!(eng.mode.kind(), ModeKind::Hold);
}

/// Command the pose whose cranks are `q` as a Hold (the engine's own FK, then `command_pose` on the next tick): the way these tests put a
/// chosen crank step in front of the guards now that no mode streams cranks (max-physical-lab/stewart-platform-2-0#1490).
fn hold_at_q(eng: &mut ControlEngine, q: [f64; LEGS]) {
    let pose = eng
        .ik
        .forward(&q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
        .unwrap();
    eng.mode = ControlMode::Hold { pose };
}

#[test]
fn stop_freezes_a_moving_trim_with_bounded_deceleration() {
    let _guard = TEST_SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let dt = 1.0 / 800.0;
    let mut trim = TrimState::new(800.0);
    trim.cur = Some([0.0; LEGS]);
    trim.cal = Some([0.3; LEGS]);
    for k in 0..160 {
        trim.update((k + 1) as f64 * dt, true, false, &ZERO_POSE, None);
    }
    let mut previous_velocity = trim.vel.expect("trim must be moving");
    assert!(previous_velocity.iter().all(|v| *v > 0.04));
    trim.frozen = true;
    let mut stopped = false;
    for k in 160..400 {
        let previous = trim.cur.expect("trim is present");
        trim.update((k + 1) as f64 * dt, true, false, &ZERO_POSE, None);
        let velocity = trim.vel.unwrap_or([0.0; LEGS]);
        let current = trim.cur.expect("trim is present");
        for i in 0..LEGS {
            assert!(
                (velocity[i] - previous_velocity[i]).abs() / dt
                    <= sp2_core::safety::RAMP_ACC + 1e-9
            );
            assert!((current[i] - previous[i] - velocity[i] * dt).abs() < 1e-12);
        }
        previous_velocity = velocity;
        if trim.vel.is_none() {
            stopped = true;
            break;
        }
    }
    assert!(stopped, "frozen trim must come to rest");
    let held = trim.cur;
    trim.update(0.6, true, false, &ZERO_POSE, None);
    assert_eq!(trim.cur, held);
}
