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

/// #1397: a held tick repeats the last tag, which the board drops, and the link time does not move. The filter must move
/// nothing on it. A nominal-tick step on a held tick reaches the next accepted tag as a velocity the board reads over one
/// span: at V = 10 deg/s that is V / T = 8000 deg/s², over the limit.
#[test]
fn a_held_tick_repeats_the_last_legs_and_moves_nothing() {
    let (mut eng, mut q_sim, mut t) = at_rest();
    let t0 = t;
    let mut spans = vec![1.0 / RATE; 200];
    spans[100] = 0.0;
    let ramp = |t: f64| Some([0.0, 0.0, 14.0 * (t - t0), 0.0, 0.0, 0.0]);
    let frames = drive_spans(&mut eng, &mut q_sim, &mut t, 1.0, &spans, 1.0, ramp);
    let (tag_before, legs_before) = frames[99];
    let (tag_held, legs_held) = frames[100];
    assert_eq!(tag_held, tag_before, "a held tick repeats the tag");
    assert_eq!(legs_held, legs_before, "the held tick moved the legs");
    let peak = board_peak_deg_s2(&frames);
    assert!(
        peak <= sp2_core::safety::accel::A_LIM,
        "the board reads {peak:.0} deg/s² across a held tick, above the limit"
    );
}

/// #1397: a held tick during the brake moves nothing either. The brake reads the same zero span as the stream does.
#[test]
fn a_held_tick_while_braking_moves_nothing() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);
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
    assert!(eng.apply_cmd(EngineCmd::Hold));
    let mut prev = q_sim;
    for k in 0..40u16 {
        // Tick 20 is held: the link time does not move, so the tag repeats.
        if k != 20 {
            t += dt;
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
            "Hold brake tripped at {k}: {:?}",
            out.tripped
        );
        let legs = out.send_q.unwrap();
        if k == 19 {
            assert_ne!(
                legs, prev,
                "the brake had already stopped before the held tick"
            );
        }
        if k == 20 {
            assert_eq!(legs, prev, "the held brake tick moved the legs");
        }
        prev = legs;
        q_sim = legs;
    }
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

/// The board's view of a stream: the peak accel of the TARGET tags the board accepts, in deg/s². This is fw_admit.c's
/// measure, `|v - v_prev| / ((dt + dt_prev) / 2)` over the accepted tag gaps (a repeated tag is dropped), so what counts
/// is what the engine tags, not its internal step.
fn board_peak_deg_s2(frames: &[(f64, [f64; LEGS])]) -> f64 {
    let mut accepted: Vec<(f64, [f64; LEGS])> = Vec::with_capacity(frames.len());
    for &(t, q) in frames {
        if accepted.last().is_none_or(|&(last, _)| t > last) {
            accepted.push((t, q));
        }
    }
    let mut peak = 0.0_f64;
    for w in accepted.windows(3) {
        let ((t0, qa), (t1, qb), (t2, qc)) = (w[0], w[1], w[2]);
        let dt_avg = 0.5 * (t2 - t0);
        for ((a, b), c) in qa.iter().zip(&qb).zip(&qc) {
            let v1 = (b - a) / (t1 - t0);
            let v2 = (c - b) / (t2 - t1);
            let accel = ((v2 - v1) / dt_avg).abs().to_degrees();
            if !accel.is_finite() {
                return f64::INFINITY;
            }
            peak = peak.max(accel);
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

/// Link spacings in units of the plant's nominal step, cycled: a held link (a zero repeats the tag), a short span, long ones.
const SPACING: [f64; 8] = [1.0, 0.0, 1.9, 0.1, 1.0, 1.4, 1.2, 1.4];

/// `count` link spans: `unit` times each entry of `pattern` in turn.
fn spans(pattern: &[f64], unit: f64, count: usize) -> Vec<f64> {
    (0..count)
        .map(|k| unit * pattern[k % pattern.len()])
        .collect()
}

/// An engine at rest at ZERO_POSE, on at `RATE`: its board pose and link time.
fn at_rest() -> (ControlEngine, [f64; LEGS], f64) {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, RATE, 200e-6, 1.0, 16);
    let mut t = 0.0;
    let q = bring_on(&mut eng, q0, &mut t, 1.0 / RATE);
    (eng, q, t)
}

/// One tick per entry of `spans` (link seconds since the last tick; a zero repeats the tag). `pose(t)` is the host's
/// target at link time `t` (None: nothing this tick). Returns the TARGET frames as (tag, q); no tick may trip.
fn drive_spans(
    eng: &mut ControlEngine,
    q_sim: &mut [f64; LEGS],
    t: &mut f64,
    scale: f64,
    spans: &[f64],
    ttl: f64,
    pose: impl Fn(f64) -> Option<[f64; 6]>,
) -> Vec<(f64, [f64; LEGS])> {
    let mut frames = Vec::with_capacity(spans.len());
    for (k, dt) in spans.iter().enumerate() {
        *t += dt;
        if let Some(p) = pose(*t) {
            assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
                pose: p,
                expires_at: *t + ttl,
            }));
        }
        let out = eng.step(TickInput {
            t: *t,
            link_up: true,
            status: Some(make_status(k as u16, BoardState::On, *t, *q_sim)),
            emergency_stop: false,
            scale,
        });
        assert!(out.tripped.is_none(), "tick {k} tripped: {:?}", out.tripped);
        *q_sim = out.send_q.unwrap();
        frames.push((*t, *q_sim));
    }
    frames
}

/// The emulator's link holds and spaces its ticks irregularly (#1397). On that spacing a 100 mm/s ramp reads to the
/// board as it does on a regular link: under the limit, and no peak above the regular one's.
#[test]
fn an_irregular_link_at_scale_one_reads_the_same_accel_as_a_regular_one() {
    let run = |pattern: &[f64]| {
        let (mut eng, mut q_sim, mut t) = at_rest();
        let t0 = t;
        let frames = drive_spans(
            &mut eng,
            &mut q_sim,
            &mut t,
            1.0,
            &spans(pattern, 1.0 / RATE, 600),
            1.0,
            move |t| Some([0.0, 0.0, 100.0 * (t - t0), 0.0, 0.0, 0.0]),
        );
        board_peak_deg_s2(&frames)
    };
    let regular = run(&[1.0]);
    let irregular = run(&SPACING);
    assert!(regular > 0.0, "the ramp moved no leg");
    assert!(
        irregular <= sp2_core::safety::accel::A_LIM,
        "the tags read {irregular:.0} deg/s² on an irregular link, above the board's limit"
    );
    assert!(
        irregular <= 1.5 * regular,
        "the irregular link reads {irregular:.0} deg/s², the regular one {regular:.0}"
    );
}

/// A stream entered after a short link span measures that span, as the board does. Were it to step the plant's nominal
/// step, the board would read the 10 mm step's first tick 18x too fast over the short gap, and trip.
#[test]
fn a_stream_entered_after_a_short_span_measures_the_boards_span() {
    let (mut eng, mut q_sim, mut t) = at_rest();
    let nominal = 1.0 / RATE;
    let entry = t + 20.0 * nominal + 0.1 * nominal;
    let mut link = vec![nominal; 20];
    link.push(0.1 * nominal);
    link.extend(vec![nominal; 60]);
    let frames = drive_spans(&mut eng, &mut q_sim, &mut t, 1.0, &link, 1.0, move |t| {
        (t >= entry - 1e-12).then_some([0.0, 0.0, 10.0, 0.0, 0.0, 0.0])
    });
    let peak = board_peak_deg_s2(&frames);
    assert!(peak > 0.0, "the stream moved no leg");
    assert!(
        peak <= sp2_core::safety::accel::A_LIM,
        "the tags read {peak:.0} deg/s² at the entry, above the board's limit"
    );
}

/// Gaps of 10, 100 and 200 ms in link time (a stalled host, a long hold) at scale 1: the filter moves over the span it is
/// given, so the board's accel stays under the limit through the gap.
#[test]
fn gaps_from_ten_to_two_hundred_ms_keep_the_accel_under_the_limit() {
    for gap in [0.010, 0.100, 0.200] {
        let (mut eng, mut q_sim, mut t) = at_rest();
        let t0 = t;
        let mut link = vec![1.0 / RATE; 200];
        link[100] = gap;
        let frames = drive_spans(&mut eng, &mut q_sim, &mut t, 1.0, &link, 1.0, move |t| {
            Some([0.0, 0.0, 100.0 * (t - t0), 0.0, 0.0, 0.0])
        });
        let peak = board_peak_deg_s2(&frames);
        assert!(
            peak <= sp2_core::safety::accel::A_LIM,
            "a {gap} s gap reads {peak:.0} deg/s², above the board's limit"
        );
    }
}

/// The filter's z on each tick of a 100 mm/s ramp over 300 link spans: nominal, or with links 52 and 53 each `pair` nominal
/// spans (a near-zero pair). Returns (link time, filter z) per tick.
fn ramp_pose_ticks(pair: f64) -> Vec<(f64, f64)> {
    let nominal = 1.0 / RATE;
    let (mut eng, mut q_sim, mut t) = at_rest();
    let t0 = t;
    let mut link = vec![nominal; 300];
    link[52] = pair * nominal;
    link[53] = pair * nominal;
    let mut ticks = Vec::with_capacity(link.len());
    for (k, dt) in link.iter().enumerate() {
        t += dt;
        let z = (100.0 * (t - t0)).min(15.0);
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [0.0, 0.0, z, 0.0, 0.0, 0.0],
            expires_at: t + 1.0,
        }));
        let out = eng.step(TickInput {
            t,
            link_up: true,
            status: Some(make_status(k as u16, BoardState::On, t, q_sim)),
            emergency_stop: false,
            scale: 1.0,
        });
        assert!(out.tripped.is_none(), "tick {k} tripped: {:?}", out.tripped);
        q_sim = out.send_q.unwrap();
        ticks.push((t, eng.setpoint[2]));
    }
    ticks
}

/// The accel the board reads at tick `c`, in the pose's units: the velocity change across its two spans over their mean.
fn pose_accel_at(ticks: &[(f64, f64)], c: usize) -> f64 {
    let ((t0, x0), (t1, x1), (t2, x2)) = (ticks[c - 1], ticks[c], ticks[c + 1]);
    let v1 = (x1 - x0) / (t1 - t0);
    let v2 = (x2 - x1) / (t2 - t1);
    ((v2 - v1) / (0.5 * (t2 - t0))).abs()
}

/// A near-zero pair inside a 100 mm/s ramp must not spike the accel the filter commands. Its spans carry no motion of the
/// target, and a filter that measures its error where it stands (not where it will be after the span) reads that missing
/// motion on the next regular tick: its PD spikes by w² × velocity × nominal (#1397). A stale error measured this way reads
/// 2249 mm/s² against a regular peak of 26 in these windows. Measured on the pose the engine commands: over a 1.25e-6 s span
/// the leg differences are amplified by the solver's rounding, the pose's are not.
#[test]
fn a_near_zero_pair_inside_a_ramp_does_not_spike_the_commanded_accel() {
    // The pair's spans reach the windows centred on ticks 51 to 55.
    let peak = |ticks: &[(f64, f64)]| {
        (51..=55)
            .map(|c| pose_accel_at(ticks, c))
            .fold(0.0_f64, f64::max)
    };
    let regular = peak(&ramp_pose_ticks(1.0));
    let pair = peak(&ramp_pose_ticks(1e-3));
    assert!(regular > 0.0, "the ramp commanded no accel");
    assert!(
        pair <= 1.25 * regular,
        "a near-zero pair inside the ramp commands {pair:.1} mm/s², the regular spacing {regular:.1}"
    );
}

/// A 100 ms and a 200 ms gap in link time (under the stall budget, so the stream is not re-seated) during a 10 mm step's
/// approach. The filter must not coast past its target over the gap: no leg runs more than 5% beyond its goal.
#[test]
fn a_gap_inside_the_stall_budget_does_not_carry_the_stream_past_its_target() {
    let ik = symmetric_ik();
    let target = [0.0, 0.0, 10.0, 0.0, 0.0, 0.0];
    let q_goal = ik.solve(&target, None, None).unwrap();
    for gap in [0.100, 0.200] {
        let (mut eng, mut q_sim, mut t) = at_rest();
        let q_start = q_sim;
        let mut link = vec![1.0 / RATE; 300];
        link[50] = gap;
        let frames = drive_spans(&mut eng, &mut q_sim, &mut t, 1.0, &link, 1.0, move |_| {
            Some(target)
        });
        let furthest = frames
            .iter()
            .map(|(_, q)| {
                (0..LEGS)
                    .filter(|&i| (q_goal[i] - q_start[i]).abs() > 1e-6)
                    .map(|i| (q[i] - q_start[i]) / (q_goal[i] - q_start[i]))
                    .fold(f64::NEG_INFINITY, f64::max)
            })
            .fold(f64::NEG_INFINITY, f64::max);
        assert!(
            furthest > 0.5,
            "the {gap} s gap run reached only {furthest:.2} of its step"
        );
        assert!(
            furthest <= 1.05,
            "a {gap} s gap carries a leg {:.1}% past its 10 mm target",
            (furthest - 1.0) * 100.0
        );
    }
}

/// A stream that stops on irregular spans brakes over the spans the board measures: the accel stays under the limit.
#[test]
fn a_brake_on_irregular_spans_keeps_the_accel_under_the_limit() {
    let (mut eng, mut q_sim, mut t) = at_rest();
    let t0 = t;
    let link = spans(&SPACING, 1.0 / RATE, 600);
    let stop = t0 + link[..300].iter().sum::<f64>();
    let frames = drive_spans(&mut eng, &mut q_sim, &mut t, 1.0, &link, 0.05, move |t| {
        (t < stop).then_some([0.0, 0.0, 100.0 * (t - t0), 0.0, 0.0, 0.0])
    });
    let peak = board_peak_deg_s2(&frames);
    assert!(peak > 0.0, "the ramp and the brake moved no leg");
    assert!(
        peak <= sp2_core::safety::accel::A_LIM,
        "the tags read {peak:.0} deg/s² in a brake on irregular spans, above the board's limit"
    );
}
