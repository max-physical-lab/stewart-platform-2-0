//! Host stall at engine level (#1199, E1): a loop clock that jumps by `FW_USB_QUIET_S` or more abandons the
//! trajectory and re-seats the setpoint to the last measured sample, with no extrapolation over the stall.
//!
//! Scenario: 800 Hz, 240 ticks into a 0.66 s Move ramp (z 0 to 6 mm), then a stall. The status the engine holds
//! is the pre-stall one (the daemon's first tick after a SIGSTOP), so the board pose stays at that sample.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::{PI, TAU};

use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::engine::*;
use sp2_core::machine::stewart::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LegGeom};
use sp2_core::safety::GuardTrip;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

const DT: f64 = 1.0 / 800.0;
const RAMP_TICKS: usize = 528;
const PRE_STALL_TICKS: usize = 240;
/// The id the ramp's trajectory is loaded under: what an abandon of it names (#1525).
const RAMP_ID: u64 = 42;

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

fn make_status(seq: u16, state: BoardState, t: f64, q: [f64; AXES]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [if state == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        }; AXES],
        clearable: false,
        now_s: t,
        off_s: 0.0,
        t_s: [t; AXES],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: 0,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

fn tick(
    eng: &mut ControlEngine,
    t: f64,
    status: Option<StatusSnapshot>,
    link_up: bool,
) -> TickOutput {
    eng.step(TickInput {
        t,
        link_t: t,
        link_up,
        status,
        emergency_stop: false,
    })
}

fn bring_on(eng: &mut ControlEngine, q0: [f64; AXES], t: &mut f64) -> [f64; AXES] {
    let mut q_sim = q0;
    for k in 0..4u16 {
        *t += DT;
        let state = if k < 2 {
            BoardState::Off
        } else {
            BoardState::On
        };
        let out = tick(eng, *t, Some(make_status(k, state, *t, q_sim)), true);
        if let Some(q) = out.send_q {
            q_sim = q;
        }
    }
    assert_eq!(eng.state, MachineState::On);
    q_sim
}

fn max_leg(v: &[f64; AXES]) -> f64 {
    v.iter().fold(0.0_f64, |m, x| m.max(x.abs()))
}

fn diff(a: &[f64; AXES], b: &[f64; AXES]) -> [f64; AXES] {
    std::array::from_fn(|i| a[i] - b[i])
}

/// The engine on the ramp after `PRE_STALL_TICKS` ticks, with what it was last fed.
struct Ramp {
    eng: ControlEngine,
    /// Time of the last pre-stall tick.
    t: f64,
    /// Sequence number of the last pre-stall status; the stall reuses it.
    status_seq: u16,
    /// The measured pose the engine was fed on the last pre-stall tick.
    pose: [f64; AXES],
    /// The command of the last pre-stall tick.
    cmd: [f64; AXES],
    /// The largest commanded step per tick before the stall (rad, max leg).
    step: f64,
    /// Sequence number for the next fresh status.
    seq: u16,
    /// The trajectory endpoint.
    q_end: [f64; AXES],
}

/// The 0.66 s cosine ramp from z 0 to 6 mm, one sample per tick.
fn ramp_samples() -> Vec<[f64; AXES]> {
    (0..=RAMP_TICKS)
        .map(|k| {
            let s = k as f64 / RAMP_TICKS as f64;
            [0.0, 0.0, 3.0 * (1.0 - (PI * s).cos()), 0.0, 0.0, 0.0]
        })
        .collect()
}

fn ramp() -> Ramp {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let q_end = ik
        .solve(&[0.0, 0.0, 6.0, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let samples = ramp_samples();
    assert!(
        eng.traj
            .load(RAMP_ID, DT, &samples, &spline_curvature(&samples))
    );
    let mut t = 0.0;
    let mut pose = bring_on(&mut eng, q0, &mut t);
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory {
        id: RAMP_ID,
        start_t: t + DT
    }));

    let mut seq: u16 = 100;
    let mut fed = pose;
    let mut cmd = pose;
    let mut step = 0.0_f64;
    let mut status_seq = seq;
    for _ in 0..PRE_STALL_TICKS {
        t += DT;
        fed = pose;
        status_seq = seq;
        let out = tick(
            &mut eng,
            t,
            Some(make_status(seq, BoardState::On, t, fed)),
            true,
        );
        step = step.max(max_leg(&diff(&out.q_cmd, &cmd)));
        cmd = out.q_cmd;
        seq = seq.wrapping_add(1);
        if let Some(q) = out.send_q {
            pose = q;
        }
    }
    Ramp {
        eng,
        t,
        status_seq,
        pose: fed,
        cmd,
        step,
        seq,
        q_end,
    }
}

/// The first tick `stall` seconds after the last pre-stall one: the loop clock jumped, the status is the old one.
fn stall_tick(r: &mut Ramp, stall: f64) -> TickOutput {
    let status = make_status(r.status_seq, BoardState::On, r.t, r.pose);
    tick(&mut r.eng, r.t + stall, Some(status), true)
}

/// A link-up tick with a fresh status at the measured pose.
fn fresh_tick(r: &mut Ramp, t: f64) -> TickOutput {
    let status = make_status(r.seq, BoardState::On, t, r.pose);
    r.seq = r.seq.wrapping_add(1);
    tick(&mut r.eng, t, Some(status), true)
}

#[test]
fn stall_on_a_live_link_reseats_to_the_last_sample() {
    let mut r = ramp();
    let gap = stall_tick(&mut r, 1.0);
    // The trajectory it ended is reported, with the stall as the cause (#1525).
    assert_eq!(
        (gap.abandons, gap.abandoned),
        (
            1,
            Some(Abandoned {
                cause: Abandon::HostStall,
                mode: ModeKind::Trajectory,
                traj_id: Some(RAMP_ID),
            })
        )
    );
    // The gap tick commands the last measured sample, not the trajectory endpoint.
    assert!(max_leg(&diff(&gap.q_cmd, &r.pose)) < 1e-9);
    assert!(max_leg(&diff(&gap.q_cmd, &r.q_end)) > 0.01);
    // At most one commanded tick (the sample lags the command by one tick), plus 10 %.
    let jump = max_leg(&diff(&gap.q_cmd, &r.cmd));
    assert!(
        jump <= 1.1 * r.step,
        "re-seat step {jump:e} rad exceeds one commanded tick {:e} rad",
        r.step
    );
    // Held at the sample for the rest of the stall, link up.
    let mut now = r.t + 1.0;
    for _ in 0..200 {
        now += DT;
        let out = fresh_tick(&mut r, now);
        assert!(max_leg(&diff(&out.q_cmd, &r.pose)) < 1e-6);
        assert!(out.send_q.is_some());
    }
}

#[test]
fn stall_with_a_link_drop_does_not_reverse() {
    let mut r = ramp();
    let gap = stall_tick(&mut r, 1.0);
    let t_drop = r.t + 1.0 + DT;
    let down = tick(&mut r.eng, t_drop, None, false);
    assert!(down.send_q.is_none());
    let back = fresh_tick(&mut r, t_drop + DT);
    // The reconnect sends the sample the gap tick already sent: no reversal toward the measured pose.
    assert!(max_leg(&diff(&back.q_cmd, &gap.q_cmd)) <= 1.1 * r.step);
    assert!(max_leg(&diff(&back.q_cmd, &r.pose)) < 1e-6);
}

/// A stall that cuts a trajectory short counts one abandoned motion (`TickOutput::abandons`, #1325); a stall in a hold abandons nothing and
/// counts nothing: the second stall below finds the engine holding the re-seated sample, and an idle stall finds it holding home.
#[test]
fn a_stall_counts_the_motion_it_abandons_and_none_in_a_hold() {
    let mut r = ramp();
    assert!(matches!(r.eng.mode, ControlMode::Trajectory { .. }));
    let gap = stall_tick(&mut r, 1.0);
    assert_eq!(gap.abandons, 1);
    assert!(matches!(r.eng.mode, ControlMode::Hold { .. }));
    let later = r.t + 2.0;
    let again = fresh_tick(&mut r, later);
    assert!(r.eng.observe_clock(later), "the second tick is a stall too");
    assert_eq!(again.abandons, 1);

    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut idle = ControlEngine::new(ik, None, 800.0, 4096);
    let mut t = 0.0;
    let pose = bring_on(&mut idle, q0, &mut t);
    let out = tick(
        &mut idle,
        t + 0.3,
        Some(make_status(7, BoardState::On, t + 0.3, pose)),
        true,
    );
    assert!(idle.observe_clock(t + 0.3), "the idle tick is a stall");
    assert_eq!(out.abandons, 0);
}

/// 0.10 s, not 0.24 s: a 240 ms gap moves the trajectory's first frame about 2.4 degrees, past the one-tick limit
/// (`a_gap_just_under_the_stall_threshold_is_judged_by_the_jump_limit`).
#[test]
fn a_short_stall_keeps_the_trajectory() {
    const UNDER_S: f64 = 0.10;
    const _: () = assert!(UNDER_S < FW_USB_QUIET_S);
    let mut r = ramp();
    let gap = stall_tick(&mut r, UNDER_S);
    // Below the stall threshold nothing is abandoned, and the first frame after this gap is inside the one-tick limit.
    assert!(matches!(r.eng.mode, ControlMode::Trajectory { .. }));
    assert!(gap.send_q.is_some());
    assert!(max_leg(&diff(&gap.q_cmd, &r.pose)) > 0.01);
}

/// Command the pose whose cranks are `q` as a Hold (the engine's own FK, then `command_pose` on the next tick): the way these tests put a
/// chosen crank step in front of the guards now that no mode streams cranks (max-physical-lab/stewart-platform-2-0#1490).
fn hold_at_q(eng: &mut ControlEngine, q: [f64; AXES]) {
    let pose = eng
        .ik
        .forward(&q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
        .unwrap();
    eng.mode = ControlMode::Hold { pose };
}

/// Hold the pose `deg` degrees from `q_hold` on leg 0.
fn step_leg0(eng: &mut ControlEngine, q_hold: [f64; AXES], deg: f64) {
    let mut q = q_hold;
    q[0] += deg.to_radians();
    hold_at_q(eng, q);
}

/// A tick 100 ms late (80 nominal ticks) carrying a 5 degree step. The nominal limit is one tick, 2 degrees: the gap
/// must not widen it, so the late frame trips.
#[test]
fn a_late_tick_does_not_admit_a_jump_the_nominal_limit_refuses() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let mut t = 0.0;
    let q_hold = bring_on(&mut eng, q0, &mut t);
    let t_late = t + 0.1;
    step_leg0(&mut eng, q_hold, 5.0);
    let out = tick(
        &mut eng,
        t_late,
        Some(make_status(4, BoardState::On, t_late, q_hold)),
        true,
    );
    assert!(
        matches!(
            out.tripped,
            Some(GuardTrip::Jump {
                from_reads: false,
                ..
            })
        ),
        "a 5 degree frame 100 ms late must trip the one-tick limit, got {:?}",
        out.tripped
    );
    assert!(out.send_q.is_none() && out.power_stop);
}

/// The same late tick with a 1.5 degree step is within one tick and goes out.
#[test]
fn a_late_tick_sends_a_jump_within_the_nominal_limit() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let mut t = 0.0;
    let q_hold = bring_on(&mut eng, q0, &mut t);
    let t_late = t + 0.1;
    step_leg0(&mut eng, q_hold, 1.5);
    let out = tick(
        &mut eng,
        t_late,
        Some(make_status(4, BoardState::On, t_late, q_hold)),
        true,
    );
    assert!(out.tripped.is_none());
    assert!(out.send_q.is_some());
}

/// Under the stall threshold the trajectory carries on, but its first frame after a 240 ms gap moves about 2.4
/// degrees, past the one-tick limit: the gap must not admit it.
#[test]
fn a_gap_just_under_the_stall_threshold_is_judged_by_the_jump_limit() {
    const GAP_S: f64 = 0.24;
    const _: () = assert!(GAP_S < FW_USB_QUIET_S);
    let mut r = ramp();
    let gap = stall_tick(&mut r, GAP_S);
    assert!(
        matches!(
            gap.tripped,
            Some(GuardTrip::Jump {
                from_reads: false,
                ..
            })
        ),
        "a 240 ms gap moves the trajectory past one tick, got {:?}",
        gap.tripped
    );
    assert!(gap.send_q.is_none() && gap.power_stop);
}

fn bare_engine() -> ControlEngine {
    ControlEngine::new(symmetric_ik(), None, 800.0, 4096)
}

#[test]
fn a_gap_of_exactly_the_threshold_is_a_stall_and_just_under_is_not() {
    let mut under = bare_engine();
    assert!(!under.observe_clock(0.0));
    assert!(!under.observe_clock(FW_USB_QUIET_S - 1e-9));

    let mut exact = bare_engine();
    assert!(!exact.observe_clock(0.0));
    assert!(exact.observe_clock(FW_USB_QUIET_S));
    // Observed again (the daemon observes a tick in its intake, then in the step), the tick answers the same way.
    assert!(exact.observe_clock(FW_USB_QUIET_S));
}

#[test]
fn a_non_finite_tick_is_not_observed() {
    let mut eng = bare_engine();
    assert!(!eng.observe_clock(0.0));
    assert!(!eng.observe_clock(f64::NAN));
    // The clock was last seen at 0.0, so reaching 0.3 is a stall.
    assert!(eng.observe_clock(0.3));
}

#[test]
fn an_idle_stall_discards_a_loaded_trajectory() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let mut t = 0.0;
    bring_on(&mut eng, q0, &mut t);
    assert!(
        eng.traj
            .load(42, DT, &ramp_samples(), &spline_curvature(&ramp_samples()))
    );
    assert!(eng.observe_clock(t + 0.3));
    // Discarded, like a link loss: a host that was away cannot vouch for the pose it would start from.
    assert!(!eng.apply_cmd(EngineCmd::StartTrajectory {
        id: 42,
        start_t: t + 0.3 + DT
    }));
}

#[test]
fn a_stall_during_an_emergency_stop_reseats_on_release() {
    let mut r = ramp();
    let t_stop = r.t + 1.0;
    let stale = make_status(r.status_seq, BoardState::On, r.t, r.pose);
    let stop = r.eng.step(TickInput {
        t: t_stop,
        link_t: t_stop,
        link_up: true,
        status: Some(stale),
        emergency_stop: true,
    });
    assert!(stop.power_stop && stop.send_q.is_none());
    // Released on a fresh stopped sample at the measured pose: the release commands that sample, unextrapolated.
    let t_rel = t_stop + DT;
    let release = tick(
        &mut r.eng,
        t_rel,
        Some(make_status(r.seq, BoardState::Stopped, t_rel, r.pose)),
        true,
    );
    assert!(release.send_q.is_none());
    assert!(max_leg(&diff(&release.q_cmd, &r.pose)) < 1e-9);
    assert!(!matches!(r.eng.mode, ControlMode::Trajectory { .. }));
}

#[test]
fn a_stall_during_a_trip_halt_reseats_on_release() {
    let mut r = ramp();
    // A 5 degree step on leg 0 trips the 2 degree per tick guard: the engine halts with the motor supply still on.
    let mut q = r.pose;
    q[0] += 5.0_f64.to_radians();
    hold_at_q(&mut r.eng, q);
    let t_trip = r.t + DT;
    let trip = fresh_tick(&mut r, t_trip);
    assert!(trip.tripped.is_some() && trip.power_stop);
    // A stall while halted: the stale status still says on, so the halt holds.
    let halted = stall_tick(&mut r, 1.0);
    assert!(halted.send_q.is_none());
    // Released on a fresh stopped sample at the measured pose.
    let t_rel = r.t + 1.0 + DT;
    let release = tick(
        &mut r.eng,
        t_rel,
        Some(make_status(r.seq, BoardState::Stopped, t_rel, r.pose)),
        true,
    );
    assert!(release.send_q.is_none());
    assert!(max_leg(&diff(&release.q_cmd, &r.pose)) < 1e-9);
}

#[test]
fn a_link_drop_after_a_stall_holds_the_last_sample() {
    let mut r = ramp();
    let _ = stall_tick(&mut r, 1.0);
    let down = tick(&mut r.eng, r.t + 1.0 + DT, None, false);
    assert!(down.send_q.is_none());
    // Nothing is fed with the link down, and the re-seat holds the last measured sample: it is not extrapolated.
    assert!(max_leg(&diff(&down.q_cmd, &r.pose)) < 1e-9);
}

#[test]
fn a_fresh_sample_on_the_stall_tick_is_re_seated_not_extrapolated() {
    let mut r = ramp();
    let t_stall = r.t + 1.0;
    // Fresh (a new sequence number), measured at the last pre-stall tick, received after the stall.
    let fresh_q: [f64; AXES] = std::array::from_fn(|i| r.pose[i] + 1e-3 * (i as f64 + 1.0));
    let fresh = StatusSnapshot {
        t_s: [r.t; AXES],
        ..make_status(r.seq, BoardState::On, t_stall, fresh_q)
    };
    let gap = tick(&mut r.eng, t_stall, Some(fresh), true);
    assert!(max_leg(&diff(&gap.q_cmd, &fresh_q)) < 1e-9);
}

#[test]
fn an_unsolvable_sample_on_a_stall_holds_without_extrapolation() {
    let ik = symmetric_ik();
    let q_home = ik.solve(&ZERO_POSE, None, None).unwrap();
    // 1.57 rad out on leg 0: the first crank vector on the probe's 0.01 rad grid that forward kinematics cannot solve.
    let mut q_bad = q_home;
    q_bad[0] += 1.57;
    // A velocity whose 0.1 s extrapolation from q_bad lands on the home pose, which forward kinematics solves.
    let q_prev: [f64; AXES] =
        std::array::from_fn(|i| q_bad[i] + 10.0 * DT * (q_bad[i] - q_home[i]));
    let mut eng = bare_engine();
    let mut t = 0.0;
    // The engine boots on the pose its next sample reads. From home that sample is 1.57 rad away under drive, a whole-turn
    // relabel that trips (#1282). The velocity at the stall is unchanged: the last two samples are q_prev and q_bad.
    bring_on(&mut eng, q_prev, &mut t);
    t += DT;
    tick(
        &mut eng,
        t,
        Some(make_status(20, BoardState::On, t, q_prev)),
        true,
    );
    // The stall: the unsolvable sample arrives 0.3 s later, measured one tick after the previous sample.
    let t_stall = t + 0.3;
    let bad = StatusSnapshot {
        t_s: [t + DT; AXES],
        ..make_status(21, BoardState::On, t_stall, q_bad)
    };
    let stall = tick(&mut eng, t_stall, Some(bad), true);
    // Forward kinematics has no pose for q_bad: the stall tick holds it and marks the pose lost.
    assert!(stall.lost_pose);
    assert!(max_leg(&diff(&stall.q_cmd, &q_bad)) < 1e-9);
    assert!(stall.tripped.is_none());
    // The next tick, same stale sample: still held at q_bad. Extrapolated, it would reach the home pose, which is
    // solvable and 1.57 rad from the command, and the guard would trip.
    let hold = tick(&mut eng, t_stall + DT, Some(bad), true);
    assert!(hold.lost_pose);
    assert!(max_leg(&diff(&hold.q_cmd, &q_bad)) < 1e-9);
    assert!(hold.tripped.is_none());
}

/// Policy (`ControlEngine::step`): a non-finite loop clock is a fault. The engine trips
/// with `NonFiniteClock`, and it holds the last command with the drives on. The hold does not reverse toward the
/// measured pose, so the acceleration guard does not trip, and the trajectory does not resume.
#[test]
fn a_non_finite_tick_halts_on_a_clock_fault_and_holds_the_last_command() {
    let mut r = ramp();
    assert!(matches!(r.eng.mode, ControlMode::Trajectory { .. }));

    let nan = tick(&mut r.eng, f64::NAN, None, true);
    assert_eq!(nan.tripped, Some(GuardTrip::NonFiniteClock));
    assert!(nan.send_q.is_none());
    assert!(!nan.power_stop, "the drives stay on");
    assert!(matches!(r.eng.mode, ControlMode::Hold { .. }));
    assert!(max_leg(&diff(&nan.q_cmd, &r.cmd)) < 1e-6);

    // Halted, not resumed: each later tick keeps the trip, sends nothing, and holds the last command.
    let mut t = r.t;
    for _ in 0..RAMP_TICKS {
        t += DT;
        let out = fresh_tick(&mut r, t);
        assert_eq!(out.tripped, Some(GuardTrip::NonFiniteClock));
        assert!(out.send_q.is_none());
        assert!(!out.power_stop);
        assert!(max_leg(&diff(&out.q_cmd, &r.cmd)) < 1e-6);
    }
}

/// A clock fault on an idle engine is a fault too: it trips and holds with the drives on, whether or not a motion is
/// in hand.
#[test]
fn a_non_finite_clock_on_an_idle_engine_trips_and_keeps_the_drives_on() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let mut t = 0.0;
    let q_hold = bring_on(&mut eng, q0, &mut t);

    let nan = tick(&mut eng, f64::NAN, None, true);
    assert_eq!(nan.tripped, Some(GuardTrip::NonFiniteClock));
    assert!(nan.send_q.is_none());
    assert!(!nan.power_stop);

    // The trip still holds on the next finite tick: nothing is sent while the board is on.
    let t_next = t + DT;
    let next = tick(
        &mut eng,
        t_next,
        Some(make_status(10, BoardState::On, t_next, q_hold)),
        true,
    );
    assert_eq!(next.tripped, Some(GuardTrip::NonFiniteClock));
    assert!(next.send_q.is_none());
    assert!(!next.power_stop);
}

/// The first cause latches: a clock fault during a jump trip keeps the jump, as a relabel does (`tick.rs`).
#[test]
fn a_non_finite_clock_during_a_trip_keeps_the_first_cause() {
    let mut r = ramp();
    // A 5 degree step on leg 0 trips the jump guard. The clock fault that follows is no new trip.
    // The crank stream is gone (b57ea2b25): a hold 5 degrees away on leg 0 is the step, as in `engine_link_time.rs`.
    let mut q = r.pose;
    q[0] += 5.0_f64.to_radians();
    let pose = r
        .eng
        .ik
        .forward(&q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
        .unwrap();
    r.eng.mode = ControlMode::Hold { pose };
    let t_trip = r.t + DT;
    let trip = fresh_tick(&mut r, t_trip);
    assert!(matches!(trip.tripped, Some(GuardTrip::Jump { .. })));

    let nan = tick(&mut r.eng, f64::NAN, None, true);
    assert!(
        matches!(nan.tripped, Some(GuardTrip::Jump { .. })),
        "the first cause latches, got {:?}",
        nan.tripped
    );
    assert!(nan.send_q.is_none());
}

/// A link time the loop cannot read (the emulator's clock file, #1371), `n` ticks mid-trajectory, then fresh ticks: it goes the way a stall
/// goes (`ControlEngine::step`). Nothing is sent on a NaN tick, the trajectory is abandoned, and no tick after it trips: the hold does not
/// reverse toward the lagging measured pose into an accel trip, which would latch (#1395 round 1: one NaN tick tripped Accel leg 5,
/// 7,969 deg/s², job 34506).
fn link_nan_mid_ramp(n: usize) {
    let mut r = ramp();
    let mut t = r.t;
    for i in 0..n {
        t += DT;
        let out = r.eng.step(TickInput {
            t,
            link_t: f64::NAN,
            link_up: true,
            status: None,
            emergency_stop: false,
        });
        assert!(
            out.send_q.is_none(),
            "a tick with no link time drove the board"
        );
        assert!(
            out.tripped.is_none(),
            "an unreadable link clock tripped: {:?}",
            out.tripped
        );
        // Reported once, for the trajectory it ended (#1525): the next NaN ticks find the engine in Hold, nothing more to abandon.
        assert_eq!(out.abandons, 1, "abandons after NaN tick {i}");
        assert_eq!(
            out.abandoned,
            Some(Abandoned {
                cause: Abandon::LinkClockUnreadable,
                mode: ModeKind::Trajectory,
                traj_id: Some(RAMP_ID),
            })
        );
    }
    assert!(!matches!(r.eng.mode, ControlMode::Trajectory { .. }));
    for k in 0..RAMP_TICKS {
        t += DT;
        let out = fresh_tick(&mut r, t);
        assert!(
            out.tripped.is_none(),
            "{n} NaN link tick(s), then fresh tick {k} tripped: {:?}",
            out.tripped
        );
    }
}

#[test]
fn a_link_time_nan_mid_trajectory_abandons_it_with_no_trip() {
    link_nan_mid_ramp(1);
}

#[test]
fn four_link_time_nans_mid_trajectory_abandon_it_with_no_trip() {
    link_nan_mid_ramp(4);
}
