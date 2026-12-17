//! Regression tests for `PoseFilter` braking on `EngineCmd::Hold` and
//! workspace-boundary anti-windup.
#![allow(clippy::unwrap_used)]

use std::f64::consts::TAU;

use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, EngineCmd, ModeKind, StatusSnapshot, TickInput};
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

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
    let d = match state {
        BoardState::On => DriveState::On,
        _ => DriveState::Off,
    };
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [d; LEGS],
        clearable: true,
        now_s: t,
        off_s: 0.0,
        t_s: [t; LEGS],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: seq,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

fn bring_on(eng: &mut ControlEngine, q0: [f64; LEGS], t: &mut f64, dt: f64) -> [f64; LEGS] {
    for k in 0..5u16 {
        *t += dt;
        eng.step(TickInput {
            t: *t,
            link_up: true,
            status: Some(make_status(k, BoardState::Off, *t, q0)),
            emergency_stop: false,
            scale: 1.0,
        });
    }
    let mut q_sim = q0;
    for k in 5..12u16 {
        *t += dt;
        let out = eng.step(TickInput {
            t: *t,
            link_up: true,
            status: Some(make_status(k, BoardState::On, *t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(out.tripped.is_none());
        q_sim = out.send_q.unwrap();
    }
    q_sim
}

#[test]
fn hold_during_pose_stream_brakes_smoothly_without_tripping() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    // Accelerate upward via PoseStream so PoseFilter builds nonzero velocity.
    for k in 0..40u16 {
        t += dt;
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [0.0, 0.0, 15.0, 0.0, 0.0, 0.0],
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(100 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(
            out.tripped.is_none(),
            "drive tripped at {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert_eq!(eng.mode.kind(), ModeKind::PoseStream);

    // Explicit Hold mid-motion must brake smoothly via PoseBrake without tripping AccelGuard.
    assert!(eng.apply_cmd(EngineCmd::Hold));
    for k in 0..160u16 {
        t += dt;
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(200 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(
            out.tripped.is_none(),
            "Hold brake tripped at {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert_eq!(eng.mode.kind(), ModeKind::Hold);
}

#[test]
fn unreachable_pose_resets_filter_for_immediate_recovery() {
    let ik = symmetric_ik();
    let (mut lo, mut hi) = (0.0f64, 300.0f64);
    for _ in 0..40 {
        let mid = 0.5 * (lo + hi);
        if ik
            .solve(&[mid, 0.0, 0.0, 0.0, 0.0, 0.0], None, None)
            .is_ok()
        {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    // Move smoothly from ZERO_POSE to lo - 0.002 mm and settle to rest before crossing boundary.
    let x_near = lo - 0.002;
    for k in 0..2200u16 {
        t += dt;
        let u = ((k as f64) / 1800.0).min(1.0);
        let x_cmd = (u * u * (3.0 - 2.0 * u)) * x_near;
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [x_cmd, 0.0, 0.0, 0.0, 0.0, 0.0],
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(100 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(
            out.tripped.is_none(),
            "approach tripped at {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }

    // Step from rest across the boundary: hits unreachable cleanly and resets filter.
    let mut saw_unreachable = false;
    for k in 0..200u16 {
        t += dt;
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [hi + 50.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(2500 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(
            out.tripped.is_none(),
            "boundary step tripped at {k}: {:?}",
            out.tripped
        );
        saw_unreachable |= out.unreachable;
        q_sim = out.send_q.unwrap();
        if saw_unreachable {
            break;
        }
    }
    assert!(saw_unreachable, "expected workspace boundary to be reached");
    // Hold unreachable command for 40 ticks: anti-windup keeps filter anchored at boundary.
    let x_at_boundary = eng.setpoint[0];
    for k in 0..40u16 {
        t += dt;
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [hi + 50.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(3000 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(out.tripped.is_none());
        assert!(out.unreachable);
        q_sim = out.send_q.unwrap();
    }

    // Return target cleanly inside workspace: filter must track back immediately (no windup).
    let mut moved_back = false;
    for k in 0..80u16 {
        t += dt;
        let u = f64::from(k + 1) / 80.0;
        let x_back = x_at_boundary - 2.0 * u * u * u;
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [x_back, 0.0, 0.0, 0.0, 0.0, 0.0],
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(3500 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(
            out.tripped.is_none(),
            "recovery tripped at {k}: {:?}",
            out.tripped
        );
        assert!(
            eng.setpoint[0] <= x_at_boundary + 1e-6,
            "filter wound up past boundary: {} > {}",
            eng.setpoint[0],
            x_at_boundary
        );
        if eng.setpoint[0] < x_at_boundary - 0.5 {
            moved_back = true;
        }
        q_sim = out.send_q.unwrap();
    }
    assert!(
        moved_back,
        "filter did not immediately track inward recovery"
    );
}

#[test]
fn fast_step_and_wave_converge_with_zero_overshoot_and_zero_trips() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    // Fast 15 mm heave step (mirrors speed=0.8 move): must settle to 15.0 with < 0.05 mm overshoot.
    let mut z_max = 0.0f64;
    for k in 0..240u16 {
        t += dt;
        let z_cmd = (15.0 * (f64::from(k) / 80.0)).min(15.0);
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [0.0, 0.0, z_cmd, 0.0, 0.0, 0.0],
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(100 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(
            out.tripped.is_none(),
            "fast heave tripped at {k}: {:?}",
            out.tripped
        );
        z_max = z_max.max(eng.setpoint[2]);
        q_sim = out.send_q.unwrap();
    }
    assert!(
        z_max <= 15.05,
        "fast heave overshot target 15.0 mm: z_max={z_max:.3}"
    );
    assert!(
        (eng.setpoint[2] - 15.0).abs() < 0.05,
        "fast heave did not settle: z={:.3}",
        eng.setpoint[2]
    );
}

#[test]
fn six_dof_combo_200hz_staircase_never_trips_accel_guard() {
    let ik = symmetric_ik();
    let start = [0.0, 0.0, 0.0, 0.0, -6.0, 0.0];
    let target = [8.0, -8.0, 10.0, 4.0, -4.0, 6.0];
    let q0 = ik.solve(&start, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    // 200 Hz staircase (updated every 4 ticks at 800 Hz) across all 6 DOFs simultaneously.
    for k in 0..800u16 {
        t += dt;
        if k % 4 == 0 {
            let s = (f64::from(k) / 400.0).min(1.0);
            let u = s * s * s * (10.0 - 15.0 * s + 6.0 * s * s);
            let mut pose = [0.0; 6];
            for i in 0..6 {
                pose[i] = start[i] + (target[i] - start[i]) * u;
            }
            assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
                pose,
                expires_at: t + 0.1,
            }));
        }
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(200 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(
            out.tripped.is_none(),
            "6-DOF combo tripped at {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    for i in 0..6 {
        assert!(
            (eng.setpoint[i] - target[i]).abs() < 0.05,
            "axis {i} did not settle: {:.3} vs {:.3}",
            eng.setpoint[i],
            target[i]
        );
    }
}

/// The pose filter steps on the plant clock: one tick spans `scale / rate_hz` link seconds, the span of the frame tags. A filter that
/// stepped `1 / rate_hz` at scale 0.25 read 16× its designed acceleration, on the tags the board reads and on the engine's guard (`t`).
/// The acceleration is measured the way the board measures it: over consecutive tag differences (firmware/g474/core/fw_admit.c).
#[test]
fn a_pose_stream_at_scale_quarter_keeps_its_designed_acceleration_on_the_tags() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    let scale = 0.25;
    let mut frames: Vec<(f64, [f64; LEGS])> = Vec::new();
    for k in 0..200u16 {
        t += scale * dt;
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [0.0, 0.0, 15.0, 0.0, 0.0, 0.0],
            expires_at: t + 1.0,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(300 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale,
        });
        assert!(out.tripped.is_none(), "tick {k} tripped: {:?}", out.tripped);
        q_sim = out.send_q.unwrap();
        frames.push((t, q_sim));
    }

    let peak = board_peak_deg_s2(&frames);
    let limit = sp2_core::safety::accel::A_LIM;
    assert!(peak > 0.0, "the stream moved no leg");
    assert!(
        peak <= limit,
        "the tags read {peak:.0} deg/s², above the board's limit {limit}"
    );
}

/// The engine's stream rate in the tests below; the plant clock runs at `scale` of it.
const RATE: f64 = 800.0;

/// The board's view of a stream: the peak second difference of the TARGET tags, in deg/s². The board measures accel over
/// consecutive tag gaps (firmware/g474/core/fw_admit.c), so what counts is what the engine tags, not its internal step.
fn board_peak_deg_s2(frames: &[(f64, [f64; LEGS])]) -> f64 {
    let mut peak = 0.0_f64;
    for w in frames.windows(3) {
        let ((t0, qa), (t1, qb), (t2, qc)) = (w[0], w[1], w[2]);
        for ((a, b), c) in qa.iter().zip(&qb).zip(&qc) {
            let v1 = (b - a) / (t1 - t0);
            let v2 = (c - b) / (t2 - t1);
            peak = peak.max(((v2 - v1) / (t2 - t1)).abs().to_degrees());
        }
    }
    peak
}

/// `ticks` ticks of a pose stream on the plant clock at `scale`. `pose(t)` is the target the host sends at link time `t`
/// (None: nothing this tick, so the last target ages out `ttl` link seconds after it was sent). Returns the TARGET frames as
/// (tag, q); no tick may trip.
fn drive_stream(
    eng: &mut ControlEngine,
    q_sim: &mut [f64; LEGS],
    t: &mut f64,
    scale: f64,
    ticks: usize,
    ttl: f64,
    pose: impl Fn(f64) -> Option<[f64; 6]>,
) -> Vec<(f64, [f64; LEGS])> {
    let step = scale / RATE;
    let mut frames = Vec::with_capacity(ticks);
    for k in 0..ticks {
        *t += step;
        if let Some(p) = pose(*t) {
            assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
                pose: p,
                expires_at: *t + ttl,
            }));
        }
        let seq = ((*t / step).round() as u64) as u16;
        let out = eng.step(TickInput {
            t: *t,
            link_up: true,
            status: Some(make_status(seq, BoardState::On, *t, *q_sim)),
            emergency_stop: false,
            scale,
        });
        assert!(out.tripped.is_none(), "tick {k} tripped: {:?}", out.tripped);
        *q_sim = out.send_q.unwrap();
        frames.push((*t, *q_sim));
    }
    frames
}

/// A 0.1 mm hold at scale 0.25, the gentlest stream there is: the board reads its designed accel on the tags.
#[test]
fn a_held_pose_at_scale_quarter_keeps_its_accel_on_the_tags() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, RATE, 200e-6, 1.0, 16);
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, 1.0 / RATE);
    let frames = drive_stream(&mut eng, &mut q_sim, &mut t, 0.25, 400, 1.0, |_| {
        Some([0.0, 0.0, 0.1, 0.0, 0.0, 0.0])
    });
    let peak = board_peak_deg_s2(&frames);
    let limit = sp2_core::safety::accel::A_LIM;
    assert!(peak > 0.0, "the hold moved no leg");
    assert!(
        peak <= limit,
        "the tags read {peak:.0} deg/s² on a 0.1 mm hold, above the board's limit {limit}"
    );
}

/// A brake at scale 0.25: a ramp of 100 mm/s in link time, then no command, so the last target expires 0.05 link s after it
/// was sent and the filter brakes from speed. The brake is the largest accel the stream asks of the board.
#[test]
fn a_brake_at_scale_quarter_keeps_its_accel_on_the_tags() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, RATE, 200e-6, 1.0, 16);
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, 1.0 / RATE);
    let ramp_start = t;
    let ramp = drive_stream(&mut eng, &mut q_sim, &mut t, 0.25, 480, 0.05, |tn| {
        Some([0.0, 0.0, 100.0 * (tn - ramp_start), 0.0, 0.0, 0.0])
    });
    let brake = drive_stream(&mut eng, &mut q_sim, &mut t, 0.25, 400, 0.05, |_| None);
    let frames: Vec<_> = ramp.into_iter().chain(brake).collect();
    let peak = board_peak_deg_s2(&frames);
    let limit = sp2_core::safety::accel::A_LIM;
    assert!(peak > 0.0, "the ramp and the brake moved no leg");
    assert!(
        peak <= limit,
        "the tags read {peak:.0} deg/s² in a brake from 100 mm/s, above the board's limit {limit}"
    );
}
