#[cfg(all(test, machine = "stewart"))]
use super::super::*;
use super::common::*;
use crate::machine::stewart::region::TiltRegion;

/// A `CrankBrake` under a live trim, braking along the outward crank direction (the direction
/// the FK edge lies in, so the drop premise holds on every leg).
fn braking_engine() -> (ControlEngine, f64, u16, [f64; AXES], [f64; AXES]) {
    use crate::machine::stewart::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let q_edge = ik
        .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur0: [f64; AXES] = [0.1f64.to_radians(); AXES];
    // A cal whose `sent + target` check lands past the FK edge: the drop's premise.
    let cal_bad: [f64; AXES] =
        core::array::from_fn(|i| q_edge[i] - q_zero[i] + (q_edge[i] - q_m5[i]) * 2.0 + cur0[i]);
    let check_q: [f64; AXES] = core::array::from_fn(|i| q_zero[i] - cur0[i] + cal_bad[i]);
    assert!(
        ik.forward(&check_q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: sent+target must be FK-unsolvable"
    );
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    let v0: [f64; AXES] = core::array::from_fn(|i| 0.05 * (q_edge[i] - q_m5[i]).signum());
    eng.mode = ControlMode::CrankBrake {
        q0: q_zero,
        v0,
        t0: t,
        dur: [0.4; AXES],
    };
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.trim.frozen = false;
    // The crafted brake and trim are a setup teleport, not a command: judge the ticks
    // from here fresh, as `on_at` does.
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    for _ in 0..2 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "setup tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert!(
        eng.trim.cur.is_some(),
        "premise: the trim must be live before the drop"
    );
    eng.trim.cal = Some(cal_bad);
    (eng, t, seq, q_sim, cur0)
}

/// The drop tick of the `CrankBrake` trim drop: the check fails and the trim drops,
/// the sent command unchanged.
fn drop_tick(
    eng: &mut ControlEngine,
    t: &mut f64,
    seq: &mut u16,
    q_sim: &mut [f64; AXES],
) -> [f64; AXES] {
    let out = tick(eng, t, seq, BoardState::On, *q_sim);
    assert!(
        out.tripped.is_none(),
        "drop tick tripped: {:?}",
        out.tripped
    );
    *q_sim = out.send_q.unwrap();
    assert!(
        eng.trim.frozen && eng.trim.cur.is_none(),
        "premise: the drop froze the trim at none"
    );
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the drop must land during the crank brake"
    );
    *q_sim
}

/// A Hold re-entering the brake in the intake window right after a trim drop brakes from
/// the raw-velocity tracker, which was updated before the drop in the pre-drop crank space:
/// unshifted, the re-entry steps the sent command by the dropped trim in one tick (#1684).
#[test]
fn a_hold_reentering_right_after_a_trim_drop_brake_does_not_step() {
    let (mut eng, mut t, mut seq, mut q_sim, _cur0) = braking_engine();
    let sent = drop_tick(&mut eng, &mut t, &mut seq, &mut q_sim);
    assert!(
        (0..AXES).all(|i| (eng.last_raw_q[i] - sent[i]).abs() <= 1e-12),
        "the drop left last_raw_q in the pre-drop crank space: {:?} vs sent {sent:?}",
        eng.last_raw_q
    );
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the Hold must re-enter the brake, mode {:?}",
        eng.mode.kind()
    );
    let mut hist = vec![sent];
    for _ in 0..50 {
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
            break;
        }
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "the re-entered brake tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    assert!(
        matches!(eng.mode, ControlMode::CrankHold { .. }),
        "premise: the re-entered brake must end in CrankHold"
    );
    let max_acc = max_accel_deg(&hist);
    assert!(
        max_acc < 5000.0,
        "the re-entry stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}

/// One tick after the drop, the raw velocity averages the reseated brake curve against the
/// tracker's last raw cranks: unshifted, it reads a spike of `cur/dt` and the next Hold
/// re-enters the brake in reverse. The fold itself is pinned by the same window: without
/// it the first post-drop tick steps by the dropped trim.
#[test]
fn a_trim_drop_during_crank_brake_folds_into_q0_and_keeps_the_raw_velocity() {
    let (mut eng, mut t, mut seq, mut q_sim, _cur0) = braking_engine();
    let sent = drop_tick(&mut eng, &mut t, &mut seq, &mut q_sim);
    let mut hist = vec![sent];
    // One tick on the folded brake curve, then the Hold re-entry the spike would poison.
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "the first post-drop tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    hist.push(q_sim);
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(
        matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "premise: the Hold must re-enter the brake, mode {:?}",
        eng.mode.kind()
    );
    for _ in 0..50 {
        if matches!(eng.mode, ControlMode::CrankHold { .. }) {
            break;
        }
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "the re-entered brake tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    let max_acc = max_accel_deg(&hist);
    assert!(
        max_acc < 5000.0,
        "the drop or the re-entry stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}

/// A trim drop in `Hold` whose sent cranks have no pose reseats into `CrankHold` at the sent
/// cranks, keeping the sent command. The drop's intake window must already read as held
/// without a pose: `setpoint` still describes the pre-drop cranks, so a pose target drained
/// there would be seeded from it and step by the dropped trim on its first tick.
#[test]
fn a_trim_drop_in_hold_past_the_fk_edge_reseats_to_crank_hold_without_a_pose() {
    use crate::machine::stewart::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let pose_edge = [0.0, 0.0, edge, 0.0, 0.0, 0.0];
    let q_edge = ik.solve(&pose_edge, None, None).unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let dq: [f64; AXES] = core::array::from_fn(|i| q_edge[i] - q_m5[i]);
    // The hold sits 5 mm below the edge, where the seeded FK still places the cranks
    // (at the edge itself it does not, and the engine would sit in lost-pose instead).
    let pose_below = [0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0];
    // A trim that pushes the sent cranks from q_m5 past the FK edge: sent = q_edge + dq/2.
    let cur0: [f64; AXES] = core::array::from_fn(|i| -dq[i] * 1.5);
    let sent_edge: [f64; AXES] = core::array::from_fn(|i| q_m5[i] - cur0[i]);
    let (mut guess, mut far) = (ZERO_POSE, f64::NEG_INFINITY);
    assert!(
        solve_fk_seeded(&ik, 0.0, &sent_edge, &mut guess, &mut far).is_none(),
        "premise: the sent cranks must have no pose"
    );
    assert!(
        ik.forward(&sent_edge, &pose_below, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: no seed places the sent cranks"
    );
    // A cal whose `sent + target` check lands past the edge: the drop's premise.
    let cal_bad: [f64; AXES] = core::array::from_fn(|i| dq[i] * 1.5);
    let check_q: [f64; AXES] = core::array::from_fn(|i| sent_edge[i] + cal_bad[i]);
    assert!(
        ik.forward(&check_q, &pose_below, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: sent+target must be FK-unsolvable"
    );

    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    // Brought on at the below-edge cranks themselves: teleporting the encoder feed there
    // afterwards would judge a relabel instead.
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_m5);
    assert!(
        !eng.lost_pose,
        "premise: the seeded FK must place the below-edge cranks"
    );
    eng.mode = ControlMode::Hold { pose: pose_below };
    eng.q = q_m5;
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.trim.frozen = false;
    // Injecting the whole trim in one tick would step the sent cranks by |cur0| against
    // the encoder feed (a Jump): ramp it in over steps the guard reads as ordinary
    // motion, judging each step fresh as `on_at` does. `cal` follows `cur` each step,
    // so the drop check (sent + target = q_m5) keeps passing.
    for k in 1..=16 {
        let f = f64::from(k) / 16.0;
        let cur_k: [f64; AXES] = core::array::from_fn(|i| cur0[i] * f);
        eng.trim.cur = Some(cur_k);
        eng.trim.cal = Some(cur_k);
        eng.last_sent = None;
        eng.accel.reset();
        eng.switch.reset();
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "injection step {k} tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
    }
    assert!(
        eng.trim.cur.is_some(),
        "premise: the trim must be live before the drop"
    );
    // The drop tick: the check fails; the Hold arm's FK of the sent cranks fails too.
    eng.trim.cal = Some(cal_bad);
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "drop tick tripped: {:?}",
        out.tripped
    );
    q_sim = out.send_q.unwrap();
    let dropped_sent = q_sim;
    assert!(
        eng.trim.frozen && eng.trim.cur.is_none(),
        "premise: the drop froze the trim at none"
    );
    assert!(
        matches!(eng.mode, ControlMode::CrankHold { .. }),
        "premise: the Hold FK-fail arm must reseat into CrankHold, mode {:?}",
        eng.mode.kind()
    );
    // The intake window the drop opened, before any tick re-judges the held cranks.
    assert!(
        eng.held_without_pose(),
        "the drop window must read as held without a pose"
    );
    assert!(
        !eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: eng.setpoint,
            expires_at: t + 1.0,
        }),
        "a pose target in the drop window must be refused, not seeded from the stale setpoint"
    );
    assert!(
        (0..AXES).all(|i| (eng.last_raw_q[i] - dropped_sent[i]).abs() <= 1e-9),
        "the drop left last_raw_q in the pre-drop crank space"
    );
    let mut hist = vec![dropped_sent];
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-drop tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
        assert!(
            (0..AXES).all(|i| q_sim[i].to_bits() == dropped_sent[i].to_bits()),
            "the post-drop tick stepped off the dropped sent cranks"
        );
    }
    assert!(
        max_accel_deg(&hist) < 5000.0,
        "the trim drop stepped the sent command"
    );
}

/// A trim drop in `PoseStream` whose sent cranks still have a pose reseats the filter at
/// that pose: the stream continues from the dropped sent cranks instead of stepping back
/// to the pre-drop filter state by the dropped trim.
#[test]
fn a_trim_drop_in_pose_stream_reseats_the_filter_at_the_sent_pose() {
    use crate::machine::stewart::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let q_edge = ik
        .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
    let cur0: [f64; AXES] = [0.1f64.to_radians(); AXES];
    // A cal whose `sent + target` check lands past the FK edge: the drop's premise.
    let cal_bad: [f64; AXES] =
        core::array::from_fn(|i| q_edge[i] - q_zero[i] + (q_edge[i] - q_m5[i]) * 2.0 + cur0[i]);
    let check_q: [f64; AXES] = core::array::from_fn(|i| q_zero[i] - cur0[i] + cal_bad[i]);
    assert!(
        ik.forward(&check_q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err(),
        "premise: sent+target must be FK-unsolvable"
    );

    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
    assert!(
        eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: ZERO_POSE,
            expires_at: t + 10.0,
        }),
        "premise: the stream must be accepted from rest"
    );
    eng.trim.cur = Some(cur0);
    eng.trim.cal = Some(cur0);
    eng.trim.frozen = false;
    // The injected trim is a setup teleport, not a command: judge the ticks from
    // here fresh, as `on_at` does.
    eng.last_sent = None;
    eng.accel.reset();
    eng.switch.reset();
    let received = t;
    let mut hist = Vec::new();
    for _ in 0..2 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "setup tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    assert!(
        eng.trim.cur.is_some(),
        "premise: the trim must be live before the drop"
    );
    // The drop tick: the check fails; FK of the sent cranks (near the zero pose) succeeds.
    eng.trim.cal = Some(cal_bad);
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
    assert!(
        out.tripped.is_none(),
        "drop tick tripped: {:?}",
        out.tripped
    );
    assert!(
        (out.aim_age_s - (t - received)).abs() < 1e-9,
        "the command followed is still the one received {} s ago: {}",
        t - received,
        out.aim_age_s
    );
    q_sim = out.send_q.unwrap();
    hist.push(q_sim);
    assert!(
        eng.trim.frozen && eng.trim.cur.is_none(),
        "premise: the drop froze the trim at none (fold arm, not the freeze arm)"
    );
    assert!(
        matches!(eng.mode, ControlMode::PoseStream { .. }),
        "premise: the stream must keep owning the command"
    );
    for _ in 0..3 {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "post-drop tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
    }
    let max_acc = max_accel_deg(&hist);
    assert!(
        max_acc < 5000.0,
        "the trim drop stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
    );
}

/// The host tells the crank zeros once. A trim dropped where `sent + target` has no pose is back in the command after the motion that leaves that
/// place, with nothing told again: forgotten there, the plate was driven by its encoders alone from then on (#2035).
#[test]
fn a_dropped_trim_is_back_after_the_motion_that_leaves_the_edge() {
    let ik = symmetric_ik();
    let edge = [0.0, 0.0, z_edge(&ik), 0.0, 0.0, 0.0];
    let high = [0.0, 0.0, edge[2] - 5.0, 0.0, 0.0, 0.0];
    let q_edge = ik.solve(&edge, None, None).unwrap();
    let q_high = ik.solve(&high, None, None).unwrap();
    // Zeros that put the cranks of `high` past the edge, and those of the zero pose short of it.
    let cal: [f64; AXES] = core::array::from_fn(|i| 1.5 * (q_edge[i] - q_high[i]));

    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_high);
    assert!(eng.apply_cmd(EngineCmd::SetCalZero(Some(cal))));
    let mut hist = Vec::new();
    let mut follow = |eng: &mut ControlEngine, pose, ticks| {
        for k in 0..ticks {
            if k % 8 == 0 {
                let taken = eng.apply_cmd(EngineCmd::SetPoseTarget {
                    pose,
                    expires_at: t + 1.0,
                });
                assert!(taken, "tick {k}: refused in {:?}", eng.mode);
            }
            let out = tick(eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(out.tripped.is_none(), "tick {k} tripped: {:?}", out.tripped);
            q_sim = out.send_q.unwrap();
            hist.push(q_sim);
        }
    };
    follow(&mut eng, high, 40);
    assert!(
        eng.trim.dropped > 0 && eng.trim.cur.is_none(),
        "premise: the edge drops the trim"
    );
    follow(&mut eng, ZERO_POSE, 12_000);
    let cur = eng.trim.cur.unwrap_or([0.0; AXES]);
    assert!(
        (0..AXES).all(|i| (cur[i] - cal[i]).abs() < 1e-9),
        "driven by {cur:?}, not by the zeros {cal:?}"
    );
    assert!(eng.setpoint[2].abs() < 1e-3, "at {:?}", eng.setpoint);
    let max_acc = max_accel_deg(&hist);
    assert!(
        max_acc < 5000.0,
        "the command stepped: {max_acc:.0} deg/s^2"
    );
}

/// The engine following a stream certified for a cone, at rest at a pose of it that leans 5 deg.
fn on_a_cone() -> (ControlEngine, f64, TiltRegion) {
    let region = TiltRegion::new([0.0; 3], [0.0, 0.0, 60.0], 20.0).unwrap();
    let ik = symmetric_ik();
    let leans = region.pose(&[0.0, 0.0, 0.0, 5.0, 0.0, 0.0]);
    let q = ik.solve(&leans, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (t, _, _) = bring_on(&mut eng, q);
    assert!(eng.apply_cmd(EngineCmd::StreamRegion(Some(region))));
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        pose: leans,
        expires_at: t + 1.0,
    }));
    assert_eq!(eng.machine.tube.region(), Some(region));
    (eng, t, region)
}

/// Wherever the filter is seated anew it stands for the pose the plate has, in the coordinates it runs in: seated on the pose's own numbers it would
/// stand 5 mm away on this cone.
#[test]
fn the_filter_is_seated_in_the_coordinates_of_its_region() {
    let off = |eng: &ControlEngine| {
        crate::machine::stewart::tube::ball_dist(
            &eng.machine.tube.pose(&eng.pose_filter.x),
            &eng.setpoint,
        )
    };
    // (the region not in force: the chain alone counts, and it starts at the pose the plate has)
    let on_chain = |eng: &mut ControlEngine| {
        let mut tube = eng.machine.tube.clone();
        tube.certify(None);
        tube.observe(&eng.setpoint).is_none()
    };
    let (mut eng, t, region) = on_a_cone();
    assert!(off(&eng) < 1e-4 && on_chain(&mut eng), "at the start");
    let held = eng.setpoint;
    eng.command_filtered(&[0.0, 0.0, 500.0, 5.0, 0.0, 0.0]);
    assert!(eng.unreachable && eng.setpoint == held);
    assert!(
        off(&eng) < 1e-4 && on_chain(&mut eng),
        "after a pose out of reach"
    );
    let sent = eng
        .ik
        .solve(
            &region.pose(&[0.0, 0.0, 0.1, 5.1, 0.0, 0.0]),
            Some(&eng.q),
            None,
        )
        .unwrap();
    eng.reseat_after_trim_drop(t, sent, [0.0; AXES]);
    assert!(eng.setpoint != held, "premise: the plate stands elsewhere");
    assert!(off(&eng) < 1e-4 && on_chain(&mut eng), "after a trim drop");
}

/// On every tick of a stream in its region and of the brake that ends it, the filter takes the step the crank check allows for the plate's own cranks:
/// the same step as a filter asked in the region's coordinates.
#[test]
fn the_filter_s_steps_are_checked_in_the_coordinates_of_its_region() {
    let (mut eng, mut t, region) = on_a_cone();
    let (mut q_sim, mut seq) = (eng.q, 100);
    let far = region.pose(&[0.0, 0.0, 0.0, 12.0, -6.0, 0.0]);
    let mut braked = 0;
    for k in 0..400 {
        if k < 40 {
            assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
                pose: far,
                expires_at: t + 1.0,
            }));
        } else if k == 40 {
            assert!(eng.apply_cmd(EngineCmd::Hold));
        }
        let (mode, mut f, mut tube) = (eng.mode, eng.pose_filter, eng.machine.tube.clone());
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(out.tripped.is_none(), "{:?}", out.tripped);
        q_sim = out.send_q.unwrap();
        let dt = eng.filter_dt();
        match mode {
            ControlMode::PoseStream { target, .. } => {
                let aim = tube.aim(&f, dt, &target, 0.0);
                tube.with_map(&eng.ik, |map| f.step_with(&aim, dt, map));
            }
            ControlMode::PoseBrake => {
                braked += 1;
                tube.with_map(&eng.ik, |map| f.brake_with(dt, map));
            }
            _ => break,
        }
        assert_eq!(
            format!("{f:?}"),
            format!("{:?}", eng.pose_filter),
            "tick {k}"
        );
    }
    assert!(braked > 5, "premise: it braked for {braked} ticks");
}

/// A stream with corners still ahead of the filter keeps its chain when another cone is said, even on a tick the filter stands still: started anew there,
/// the way to the next target would cut the corners.
#[test]
fn a_region_is_not_taken_with_corners_ahead() {
    let (mut eng, _, region) = on_a_cone();
    assert!(eng.apply_cmd(EngineCmd::StreamRegion(None)));
    eng.take_stream();
    assert_eq!(
        eng.machine.tube.region(),
        None,
        "at rest with nothing ahead"
    );
    let mut corner = eng.setpoint;
    for i in [0, 1] {
        corner[i] += 10.0;
        eng.machine.tube.aim(&eng.pose_filter, DT, &corner, 0.0);
    }
    assert!(!eng.machine.tube.caught_up() && !eng.pose_filter.is_moving());
    assert!(eng.apply_cmd(EngineCmd::StreamRegion(Some(region))));
    eng.take_stream();
    assert!(eng.machine.tube.region().is_none() && !eng.machine.tube.caught_up());
}
