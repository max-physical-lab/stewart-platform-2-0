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
            link_t: t,
            link_up: true,
            status: Some(make_status(100 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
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
            link_t: t,
            link_up: true,
            status: Some(make_status(200 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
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

/// Rests the stream filter `short` mm short of the edge of the reach (it stops a standoff short of its target, 0.2 um at the linear axes: `PoseFilter::need`),
/// then steps a far target across the edge. `clean`: the crossing is the unreachable reset and the filter recovers; not clean: the first step
/// lands in the edge's steep band and the guard trips.
fn edge_crossing(short: f64, clean: bool) {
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

    // Move smoothly from ZERO_POSE to the edge of the reach and settle to rest before crossing boundary.
    let x_near = lo - short;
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
            link_t: t,
            link_up: true,
            status: Some(make_status(100 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
        });
        assert!(
            out.tripped.is_none(),
            "approach tripped at {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }

    // On main the filter rested within 3 um of its target and a step from rest (a dt^2 = 7 um at the linear axes' 4500 mm/s^2) left the reach
    // outright (rest 2.8, 4.8, 6.8 um: clean; 8.8 um and farther: the step lands 1-2 um inside the edge, where a crank's gain is 10^5 deg/s^2
    // per mm, and the guard trips: 254300 deg/s^2). The filter's standoff (0.2 um) leaves the same rests.
    let rest_gap = lo - eng.setpoint[0];
    if clean {
        assert!(
            (0.0..0.008).contains(&rest_gap),
            "the approach rests {rest_gap:.6} mm inside the edge"
        );
    } else {
        assert!(
            rest_gap > 0.009,
            "the approach rests {rest_gap:.6} mm inside the edge: not far enough to show the steep band"
        );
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
            link_t: t,
            link_up: true,
            status: Some(make_status(2500 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
        });
        if !clean {
            // (the known steep band: max-physical-lab/stewart-platform-2-0#1504; a rest farther than a step from the edge enters it at speed)
            assert!(
                out.tripped.is_some(),
                "a rest {rest_gap:.6} mm from the edge crossed without a trip: the steep band is gone, drop this test"
            );
            return;
        }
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
            link_t: t,
            link_up: true,
            status: Some(make_status(3000 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
        });
        assert!(out.tripped.is_none());
        assert!(out.unreachable);
        q_sim = out.send_q.unwrap();
    }

    // Return target cleanly inside workspace: filter must track back immediately (no windup).
    let mut moved_back = false;
    let recovery = 80u16;
    for k in 0..recovery {
        t += dt;
        let u = f64::from(k + 1) / f64::from(recovery);
        let x_back = x_at_boundary - 2.0 * u * u * u;
        assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [x_back, 0.0, 0.0, 0.0, 0.0, 0.0],
            expires_at: t + 0.1,
        }));
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(3500 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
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
            link_t: t,
            link_up: true,
            status: Some(make_status(100 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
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
            link_t: t,
            link_up: true,
            status: Some(make_status(200 + k, BoardState::On, t, q_sim)),
            emergency_stop: false,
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

#[test]
fn unreachable_pose_resets_filter_for_immediate_recovery() {
    edge_crossing(0.002, true);
}

/// The old premise's neighbour, kept: a rest farther from the edge than one step, the next target across it. The first step lands in the
/// edge's steep band and the guard trips (as it does on main from a rest 8.8 um or more from the edge, #1504).
#[test]
fn a_rest_farther_from_the_edge_than_a_step_enters_its_steep_band_and_trips_the_guard() {
    edge_crossing(0.010, false);
}
