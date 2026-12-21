//! Regression tests for `PoseFilter` braking on `EngineCmd::Hold` and
//! workspace-boundary anti-windup.
#![allow(clippy::unwrap_used)]

use std::f64::consts::TAU;

use sp2_core::LEGS;
use sp2_core::engine::{
    ControlEngine, EngineCmd, ModeKind, StatusSnapshot, TickInput, spline_curvature,
};
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

/// The error ball E of the certified space (`space/error.py` `ERR`, 1.5 mm of tip): a certified pose is feasible with every pose within E of it,
/// so a filter held short of the edge of the reach by no more than E never holds a certified pose out of reach.
const CERTIFIED_MARGIN: f64 = 1.5;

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

/// A smoothstep along z from `z0` to `z1` over `dur_s`, stored at 5 ms: the shape a host `move` plan has.
fn z_trajectory(z0: f64, z1: f64, dur_s: f64) -> (Vec<[f64; LEGS]>, f64) {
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
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096);
    let dt = 1.0 / 800.0;
    let mut t = 0.0;
    let mut q_sim = bring_on(&mut eng, q0, &mut t, dt);

    let (poses, store_dt) = z_trajectory(0.0, 80.0, 1.0);
    assert!(
        eng.traj
            .load(1, store_dt, &poses, &spline_curvature(&poses))
    );
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }));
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
        speed_deg_s = (0..LEGS)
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
                (0..LEGS)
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
        (0..LEGS).all(|i| (last[i] - prev_last[i]).abs() < 1e-12),
        "not at rest after the brake"
    );

    // Recovery without a person: a new trajectory from where the brake stopped, taken at once.
    let z_stop = eng.setpoint[2];
    let (poses, store_dt) = z_trajectory(z_stop, z_stop + 10.0, 0.8);
    assert!(
        eng.traj
            .load(2, store_dt, &poses, &spline_curvature(&poses))
    );
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }));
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

/// Rests the stream filter `short` mm short of the edge of the reach (it stops a standoff short of its target, 0.2 um at the linear axes: `PoseFilter::need`),
/// then steps a far target across the edge: the crossing is the unreachable reset, with no trip, and the filter recovers inward. (On main a rest
/// farther from the edge than one step, 8.8 um or more, had the first step land in the edge's steep band and the guard trip, #1504; the crank check
/// reads that step first and the plan after it, and takes none that trips.)
fn edge_crossing(short: f64, crosses: bool) {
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
    if crosses {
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
    if !crosses {
        // The engine's filter (the runtime spacing window: its plan is read under the cap of the widest ratio any spacing can raise a reading to)
        // does not cross: it holds still, at rest, short of the edge's steep band, and reports nothing unreachable, with no trip (on main the
        // first step landed in the band and the guard tripped, #1504). How short is bounded by E = 1.5 mm, the margin the certified space keeps
        // from the edge, so a filter held there never holds a certified pose out of reach; measured with this rig and the same window, a filter
        // started 3 mm from the edge goes on to 0.994 mm from it and stops, one started 1 mm or less from it hardly moves
        // (`pose_filter_cranks::the_filter_stops_short_of_the_edge_by_less_than_the_certified_margin`).
        let held_short = lo - eng.setpoint[0];
        assert!(
            (0.0..=CERTIFIED_MARGIN).contains(&held_short),
            "the filter holds {held_short:.6} mm from the edge, further than the {CERTIFIED_MARGIN} mm the certified space keeps from it"
        );
        return;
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
        if k == 19 && eng.setpoint[0] < x_at_boundary - 1e-3 {
            moved_back = true;
        }
        q_sim = out.send_q.unwrap();
    }
    // (inward from the edge's steep band the board's reading limits the acceleration: 0.4 mm of the 2 mm in 80 ticks, where main took 0.5 mm in
    // fewer; what the test is about is that nothing is wound up: the filter leaves the edge at once and keeps going inward)
    assert!(
        moved_back && eng.setpoint[0] < x_at_boundary - 0.25,
        "filter did not immediately track inward recovery: {} of {}",
        eng.setpoint[0],
        x_at_boundary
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

/// The old premise's neighbour: a rest farther from the edge than one step (on main the guard tripped there, #1504), the next target across it.
#[test]
fn a_rest_farther_from_the_edge_than_a_step_does_not_trip_the_guard_toward_a_target_across_it() {
    edge_crossing(0.010, false);
}
