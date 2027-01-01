#[cfg(all(test, machine = "stewart"))]
use super::super::*;
use super::common::*;
use crate::safety::turnjump::{turn_rad, v_max_rad_s};
use crate::tag_grid::A_G;

const TURN_RAD: f64 = turn_rad(0);

/// A brake whose tail leaves the FK-solvable set must command the brake curve every
/// tick regardless: FK is pose bookkeeping here, and freezing at the first unsolvable
/// crank drops the commanded speed to zero in one tick (#1684's failure, on the brake).
#[test]
fn brake_past_the_fk_edge_keeps_commanding_the_brake_curve() {
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let q_edge = ik
        .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_m5 = ik
        .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let dq: [f64; AXES] = core::array::from_fn(|i| q_edge[i] - q_m5[i]);
    // Two 5 mm steps past the edge: outside the FK branch image altogether, so no
    // seed solves it (the premise) — not even the tracked previous pose.
    let q_end: [f64; AXES] = core::array::from_fn(|i| q_edge[i] + dq[i] * 2.0);
    let (mut guess, mut far) = (ZERO_POSE, f64::NEG_INFINITY);
    assert!(
        solve_fk_seeded(&ik, 0.0, &q_end, &mut guess, &mut far).is_none(),
        "premise: the brake tail must be FK-unsolvable"
    );
    let v0: [f64; AXES] = core::array::from_fn(|i| dq[i] * 40.0);
    let vmax_deg = v0.iter().map(|v| v.abs()).fold(0.0, f64::max).to_degrees();
    let dur = vmax_deg / 2000.0;
    let q0: [f64; AXES] = core::array::from_fn(|i| q_end[i] - v0[i] * dur / 2.0);

    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = on_at(&mut eng, q0);
    let t0 = t;
    eng.mode = ControlMode::CrankBrake {
        q0,
        v0,
        t0,
        dur: [dur; AXES],
    };
    let mut hist: Vec<[f64; AXES]> = Vec::new();
    let mut unreachable_ticks = 0u32;
    let mut frozen_unreachable = 0u32;
    for k in 0..((dur / DT).ceil() as u32 + 10) {
        let was = hist.last().copied();
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "brake past the FK edge tripped at tick {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        if out.unreachable {
            unreachable_ticks += 1;
            // While the brake still runs the command must keep moving; after it
            // ends, CrankHold rightly repeats the final cranks.
            if t - t0 < dur && was == Some(q_sim) {
                frozen_unreachable += 1;
            }
        }
        hist.push(q_sim);
    }
    assert!(
        unreachable_ticks > 0,
        "premise: FK never failed during the brake"
    );
    assert_eq!(
        frozen_unreachable, 0,
        "the command froze on an FK-failed brake tick"
    );
    let max_acc = hist
        .windows(3)
        .map(|w| {
            (0..AXES)
                .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                .fold(0.0, f64::max)
                .to_degrees()
        })
        .fold(0.0, f64::max);
    assert!(
        max_acc < 5000.0,
        "per-tick commanded accel {max_acc:.0} deg/s^2 over the guard"
    );
}

/// The brake ends holding its final crank angles bit-for-bit: landing into
/// `Hold{FK(q)}` and re-solving IK stepped by the FK->IK round-trip residual.
#[test]
fn brake_end_holds_the_final_crank_bits() {
    let ik = symmetric_ik();
    let q_end = ik
        .solve(&[0.0, 0.0, 20.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_15 = ik
        .solve(&[0.0, 0.0, 15.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let v0: [f64; AXES] = core::array::from_fn(|i| (q_end[i] - q_15[i]) * 8.0);
    let dur = 0.08;
    let q0: [f64; AXES] = core::array::from_fn(|i| q_end[i] - v0[i] * dur / 2.0);

    let mut eng = ControlEngine::new(ik, None, 800.0, 16);
    let (mut t, mut seq, mut q_sim) = on_at(&mut eng, q0);
    let t0 = t;
    eng.mode = ControlMode::CrankBrake {
        q0,
        v0,
        t0,
        dur: [dur; AXES],
    };
    let mut sent: Vec<[f64; AXES]> = Vec::new();
    let mut end_tick = None;
    for k in 0..((dur / DT).ceil() as usize + 6) {
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "brake tripped at {k}: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        sent.push(q_sim);
        if end_tick.is_none() && t - t0 >= dur {
            end_tick = Some(sent.len() - 1);
        }
    }
    let end = end_tick.expect("the brake ended within the tick run");
    let q_final = sent[end];
    for (k, q) in sent.iter().enumerate().skip(end + 1) {
        assert!(
            (0..AXES).all(|i| q[i].to_bits() == q_final[i].to_bits()),
            "tick {k} after the brake end stepped off the final cranks: {q:?} vs {q_final:?}"
        );
    }
}

/// A driven relabel stops the tick before the raw-velocity update: the tracker must
/// be reset there, or the next measured velocity averages across the encoder jump.
#[test]
fn a_relabel_resets_the_raw_velocity_tracker() {
    let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
    let q_zero = eng.q;
    let (mut t, mut seq, _) = bring_on(&mut eng, q_zero);
    for _ in 0..3 {
        tick(&mut eng, &mut t, &mut seq, BoardState::On, q_zero);
    }
    assert!(eng.last_raw_t.is_finite(), "premise: tracker was live");
    let mut q_jump = q_zero;
    q_jump[0] += TURN_RAD;
    let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_jump);
    assert!(
        out.tripped.is_some(),
        "premise: the jump must judge a driven relabel and trip"
    );
    assert!(
        eng.last_raw_t.is_nan() && eng.raw_vel == [0.0; AXES],
        "the relabel tick left a stale raw-velocity tracker behind"
    );
}

/// Same reset on the non-finite-time early return.
#[test]
fn a_non_finite_tick_resets_the_raw_velocity_tracker() {
    let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
    let q_zero = eng.q;
    let (t, seq, _) = bring_on(&mut eng, q_zero);
    assert!(eng.last_raw_t.is_finite(), "premise: tracker was live");
    let out = eng.step(TickInput {
        t: f64::NAN,
        link_t: t,
        link_up: true,
        status: Some(status(seq + 1, BoardState::On, t, q_zero)),
        emergency_stop: false,
    });
    assert!(out.tripped.is_some(), "premise: a non-finite tick trips");
    assert!(
        eng.last_raw_t.is_nan() && eng.raw_vel == [0.0; AXES],
        "the non-finite tick left a stale raw-velocity tracker behind"
    );
}

/// An encoder jump must not create a long brake: `enter_crank_brake` clamps each
/// leg's initial brake velocity to the crank ceiling `V_MAX_RAD_S`.
#[test]
fn brake_velocity_from_a_jumped_reading_is_clamped() {
    let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
    let q_at_rest = eng.q;
    let (t, _seq, _) = bring_on(&mut eng, q_at_rest);
    eng.mode = ControlMode::Trajectory {
        start_t: t,
        dt: 0.005,
        len: 1,
        id: 7,
    };
    eng.raw_vel = [100.0; AXES];
    eng.last_raw_q = eng.q;
    eng.last_raw_t = t;
    assert!(eng.apply_cmd(EngineCmd::Hold));
    let ControlMode::CrankBrake { v0, dur, .. } = eng.mode else {
        panic!(
            "premise: the jumped velocity must enter a crank brake, got {:?}",
            eng.mode.kind()
        );
    };
    let dur = dur[0];
    assert!(
        v0.iter().all(|v| v.abs() <= v_max_rad_s(0) + 1e-12),
        "brake velocity past the crank ceiling: {v0:?}"
    );
    let dur_max = v_max_rad_s(0).to_degrees() / (A_G / 2.0);
    assert!(
        dur <= dur_max + 1e-9,
        "brake duration {dur} s past the clamped bound {dur_max} s"
    );
}

/// The brake is planned at the spacing-ratio cap `a_cap_at(rho_max)`, not at `A_G`: at the
/// declared window's ratio (about 40 at 800 Hz) the board reads a velocity stepped by `a * dt` at
/// `a * 2rho/(1+rho)`. All-uniform-spacing brake tests cannot tell the two apart (`rho = 1` makes them equal).
#[test]
fn a_brake_at_a_wide_spacing_window_plans_at_the_spacing_ratio_cap() {
    use crate::tag_grid::{a_cap_at, filter_spacing_window};
    let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
    let q_at_rest = eng.q;
    let (t, _seq, _) = bring_on(&mut eng, q_at_rest);
    eng.mode = ControlMode::Trajectory {
        start_t: t,
        dt: 0.005,
        len: 1,
        id: 7,
    };
    let v_deg: f64 = 200.0;
    eng.raw_vel = [v_deg.to_radians(); AXES];
    eng.last_raw_q = eng.q;
    eng.last_raw_t = t;
    assert!(eng.apply_cmd(EngineCmd::Hold));
    let ControlMode::CrankBrake { dur, .. } = eng.mode else {
        panic!(
            "premise: the moving trajectory must brake, got {:?}",
            eng.mode.kind()
        );
    };
    let dur = dur[0];
    let (least, greatest) = filter_spacing_window(800.0);
    let rho = greatest / least;
    assert!(
        rho > 2.0,
        "premise: the 800 Hz window ratio must exceed 2: {rho}"
    );
    let cap = a_cap_at(rho).min(A_G);
    let expected = v_deg / cap;
    assert!(
        (dur - expected).abs() < 1e-9,
        "brake planned over {dur} s, want vmax/a_cap_at(rho_max) = {expected} s (rho {rho:.1})"
    );
    assert!(
        v_deg / A_G < expected - 1e-9,
        "premise: at this ratio the spacing cap must sit under A_G"
    );
}

/// An emergency stop ends the tick before the raw-velocity update, like a relabel: the
/// tracker must be reset there, or the next measured velocity averages across the stop.
#[test]
fn an_emergency_stop_resets_the_raw_velocity_tracker() {
    let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
    let q_zero = eng.q;
    let (mut t, mut seq, _) = bring_on(&mut eng, q_zero);
    for _ in 0..3 {
        tick(&mut eng, &mut t, &mut seq, BoardState::On, q_zero);
    }
    assert!(eng.last_raw_t.is_finite(), "premise: tracker was live");
    eng.raw_vel = [1.0; AXES];
    t += DT;
    let out = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(status(seq + 1, BoardState::On, t, q_zero)),
        emergency_stop: true,
    });
    assert!(
        out.power_stop,
        "premise: the emergency tick stops the board"
    );
    assert!(
        eng.last_raw_t.is_nan() && eng.raw_vel == [0.0; AXES],
        "the emergency-stop tick left a stale raw-velocity tracker behind"
    );
}

/// A non-finite link clock resets the tracker before the motion is abandoned: the
/// abandonment's Stop must not brake from a velocity measured before the gap.
#[test]
fn a_non_finite_link_time_resets_the_raw_velocity_tracker_before_abandoning() {
    let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
    let q_zero = eng.q;
    let (mut t, seq, _) = bring_on(&mut eng, q_zero);
    eng.mode = ControlMode::Trajectory {
        start_t: t,
        dt: 0.005,
        len: 1,
        id: 7,
    };
    eng.raw_vel = [1.0; AXES];
    eng.last_raw_q = eng.q;
    eng.last_raw_t = t;
    t += DT;
    let out = eng.step(TickInput {
        t,
        link_t: f64::NAN,
        link_up: true,
        status: Some(status(seq + 1, BoardState::On, t, q_zero)),
        emergency_stop: false,
    });
    assert!(
        out.send_q.is_none(),
        "premise: a link-clock tick drives nothing"
    );
    assert!(
        eng.last_raw_t.is_nan() && eng.raw_vel == [0.0; AXES],
        "the link-clock tick left a stale raw-velocity tracker behind"
    );
    assert!(
        !matches!(eng.mode, ControlMode::CrankBrake { .. }),
        "the abandonment braked from the pre-gap velocity the reset was meant to forget"
    );
}
