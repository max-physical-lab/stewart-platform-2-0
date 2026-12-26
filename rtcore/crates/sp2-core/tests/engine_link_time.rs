//! The engine's two times (#1309): a tick has a protocol time `t` (what the board differences: the pose filter, the guards, the TARGET tag)
//! and a link time `link_t` (the plant's clock: a stream's TTL, the host-stall check, the clock a STATUS sample is mapped on). At a link
//! scale other than 1, and while the emulator holds link time, the two differ; each judgement must read its own.
#![allow(clippy::unwrap_used)]

use std::f64::consts::TAU;

use sp2_core::LEGS;
use sp2_core::engine::*;
use sp2_core::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LegGeom, ZERO_POSE};
use sp2_core::tag_grid::FILTER_DT_MAX_S;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

const DT: f64 = 1.0 / 800.0;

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
        qok: QOK_ALL,
        tgt: seq,
        ack: 0,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

/// One tick at protocol time `t`, link time `link_t`, fed the status the board would hold at its last command (its clock is link time).
fn go(
    eng: &mut ControlEngine,
    t: f64,
    link_t: f64,
    seq: &mut u16,
    q: &mut [f64; LEGS],
) -> TickOutput {
    let status = make_status(*seq, BoardState::On, link_t, *q);
    *seq = seq.wrapping_add(1);
    let out = eng.step(TickInput {
        t,
        link_t,
        link_up: true,
        status: Some(status),
        emergency_stop: false,
    });
    if let Some(sent) = out.send_q {
        *q = sent;
    }
    out
}

/// The engine on, at the rest pose, with the board's clock and the loop's agreeing at 0 (link time `link0` at protocol time `t0`).
fn on_at_rest() -> (ControlEngine, [f64; LEGS], u16, f64) {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let (mut seq, mut q, mut t) = (0u16, q0, 0.0);
    for state in [
        BoardState::Off,
        BoardState::Off,
        BoardState::On,
        BoardState::On,
    ] {
        t += DT;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(make_status(seq, state, t, q)),
            emergency_stop: false,
        });
        seq += 1;
        if let Some(sent) = out.send_q {
            q = sent;
        }
    }
    assert_eq!(eng.state, MachineState::On);
    (eng, q, seq, t)
}

/// At link scale 0.25 the plant runs a quarter as fast as the loop's own clock: a stream's TTL of 50 ms is 50 ms of link time, 200 ms
/// of tick time (160 ticks), not 40 ticks.
#[test]
fn a_streams_ttl_counts_link_time() {
    const SCALE: f64 = 0.25;
    const TTL: f64 = 0.05;
    let (mut eng, mut q, mut seq, t0) = on_at_rest();
    let pose = [0.0, 0.0, 0.5, 0.0, 0.0, 0.0];
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose,
        expires_at: t0 + TTL,
    }));
    let mut expired_at = None;
    for k in 1..=400u32 {
        let (t, link_t) = (t0 + f64::from(k) * DT, t0 + f64::from(k) * DT * SCALE);
        let out = go(&mut eng, t, link_t, &mut seq, &mut q);
        if out.stream_expired && expired_at.is_none() {
            expired_at = Some(k);
        }
    }
    assert!(expired_at.is_some(), "the stream never expired");
    let k = expired_at.unwrap();
    let want = (TTL / (DT * SCALE)).round() as u32; // 160
    assert!(
        k.abs_diff(want) <= 2,
        "expired at tick {k}: the TTL is {TTL} s of link time, {want} ticks at scale {SCALE} (a TTL on tick time would end at {})",
        (TTL / DT).round()
    );
}

/// A stall is a gap in link time. A loop that ticks on a 1 s gap of its own clock while the plant moved 4 ms is no stall; a plant that
/// jumped FW_USB_QUIET_S while the loop's clock moved one tick is one.
#[test]
fn a_host_stall_is_a_gap_in_link_time() {
    // A trajectory loaded and started: a stall abandons it, no stall keeps it.
    let started = |gap_t: f64, gap_link: f64| {
        let (mut eng, mut q, mut seq, t0) = on_at_rest();
        let ramp: Vec<[f64; LEGS]> = (0..=400)
            .map(|k| [0.0, 0.0, 0.01 * f64::from(k) / 400.0, 0.0, 0.0, 0.0])
            .collect();
        assert!(eng.traj.load(1, DT, &ramp, &spline_curvature(&ramp)));
        assert!(eng.apply_cmd(EngineCmd::StartTrajectory {
            id: 1,
            start_t: t0 + DT
        }));
        let (mut t, mut link_t) = (t0, t0);
        for _ in 0..20 {
            t += DT;
            link_t += DT;
            go(&mut eng, t, link_t, &mut seq, &mut q);
        }
        assert!(matches!(eng.mode, ControlMode::Trajectory { .. }));
        go(&mut eng, t + gap_t, link_t + gap_link, &mut seq, &mut q);
        matches!(eng.mode, ControlMode::Trajectory { .. })
    };
    assert!(
        !started(DT, FW_USB_QUIET_S),
        "a gap of FW_USB_QUIET_S in link time is a stall: the trajectory is abandoned"
    );
    assert!(
        started(FW_USB_QUIET_S, 4.0 * DT),
        "a gap in the loop's own clock alone is no stall: the trajectory goes on"
    );
}

/// A link clock that cannot be read gives a NaN link time: that is not a tick (nothing driven, nothing fed), and a stream's TTL cannot
/// count on it.
#[test]
fn a_non_finite_link_time_is_not_a_tick() {
    let (mut eng, mut q, mut seq, t0) = on_at_rest();
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: [0.0, 0.0, 0.5, 0.0, 0.0, 0.0],
        expires_at: t0 + 10.0,
    }));
    let out = go(&mut eng, t0 + DT, f64::NAN, &mut seq, &mut q);
    assert!(
        out.send_q.is_none(),
        "a tick with no link time drove the board"
    );
}

/// A link clock unreadable for a while is the emulator's clock file (`LinkTime::now`, sp2-daemon/src/link_clock/link_time.rs): no fault. Nothing is
/// driven while link time is NaN, nothing trips, and once the file reads again the engine drives again: in a hold, the stream
/// abandoned as a stall abandons it (#1395).
#[test]
fn a_link_time_that_reads_again_drives_on_with_no_trip() {
    let (mut eng, mut q, mut seq, t0) = on_at_rest();
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: [0.0, 0.0, 0.5, 0.0, 0.0, 0.0],
        expires_at: t0 + 10.0,
    }));
    let mut t = t0;
    for _ in 0..8 {
        t += DT;
        go(&mut eng, t, t, &mut seq, &mut q);
    }
    for _ in 0..4 {
        t += DT;
        let out = go(&mut eng, t, f64::NAN, &mut seq, &mut q);
        assert!(
            out.send_q.is_none(),
            "a tick with no link time drove the board"
        );
        assert!(
            out.tripped.is_none(),
            "an unreadable link clock tripped: {:?}",
            out.tripped
        );
    }
    let mut sent = 0;
    for _ in 0..8 {
        t += DT;
        let out = go(&mut eng, t, t, &mut seq, &mut q);
        assert!(
            out.tripped.is_none(),
            "the link clock read again and the engine tripped: {:?}",
            out.tripped
        );
        sent += usize::from(out.send_q.is_some());
    }
    assert!(
        sent >= 7,
        "the engine drove {sent} of 8 ticks after the link clock read again"
    );
    assert_eq!(eng.state, MachineState::On);
}

/// A NaN protocol time is a fault in the loop's clock wherever link time comes from: on REAL there is no clock file and link time is the
/// wall clock (`LinkTime::now` with no clock, sp2-daemon/src/link_clock/link_time.rs), finite. The engine trips `NonFiniteClock`, and the trip
/// latches: the next finite tick sends nothing while the board is on (#1395).
#[test]
fn a_nan_protocol_time_under_a_readable_link_clock_trips_and_latches() {
    let (mut eng, mut q, mut seq, t0) = on_at_rest();
    let nan = go(&mut eng, f64::NAN, t0 + DT, &mut seq, &mut q);
    assert_eq!(
        nan.tripped,
        Some(sp2_core::safety::GuardTrip::NonFiniteClock)
    );
    assert!(nan.send_q.is_none());
    for k in 2..6 {
        let t = t0 + k as f64 * DT;
        let out = go(&mut eng, t, t, &mut seq, &mut q);
        assert_eq!(
            out.tripped,
            Some(sp2_core::safety::GuardTrip::NonFiniteClock)
        );
        assert!(
            out.send_q.is_none(),
            "a latched clock fault drove the board"
        );
    }
}

/// The guards judge what the board differences: the TARGETs over their tags (`t`), never over the link clock. Here `t` is a regular grid
/// and the link clock holds (two ticks the same link time) and jitters by a millisecond: on `t` the pose stream is clean; a guard that
/// read the link clock would see zero-length and short spans.
#[test]
fn the_guards_read_protocol_time_while_link_time_holds_and_jitters() {
    let (mut eng, mut q, mut seq, t0) = on_at_rest();
    let mut tripped = None;
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: [0.0, 0.0, 2.0, 0.0, 0.0, 0.0],
        expires_at: t0 + 100.0,
    }));
    let mut link_t = t0;
    for k in 1..=600u32 {
        let t = t0 + f64::from(k) * DT;
        // the plant's clock: it holds on every 7th tick and runs short or long by up to 1 ms on the others
        link_t = if k % 7 == 0 {
            link_t
        } else {
            t + 0.001 * (f64::from(k % 5) / 4.0 - 0.5)
        }
        .max(link_t);
        let out = go(&mut eng, t, link_t, &mut seq, &mut q);
        if out.tripped.is_some() && tripped.is_none() {
            tripped = Some((k, out.tripped));
        }
    }
    assert!(
        tripped.is_none(),
        "the guards tripped on link-time jitter: {tripped:?}"
    );
}

/// The jump limit is one tick of protocol time, however far the link clock ran: a plant that jumped 0.1 s of link time (less than a
/// stall) while the TARGET tags stayed one tick apart must not admit a 5 degree step. A limit that grew with link time would walk it.
#[test]
fn the_jump_limit_does_not_grow_with_a_gap_in_link_time() {
    let (mut eng, q_hold, mut seq, t0) = on_at_rest();
    let mut q_target = q_hold;
    q_target[0] += 5.0_f64.to_radians();
    hold_at_q(&mut eng, q_target);
    let mut q = q_hold;
    let out = go(&mut eng, t0 + DT, t0 + 0.1, &mut seq, &mut q);
    // `ticks` is the span in the trip text: one tick of protocol time, not the 80 ticks the link clock ran.
    assert!(
        matches!(
            out.tripped,
            Some(sp2_core::safety::GuardTrip::Jump { ticks, .. }) if (ticks - 1.0).abs() < 1e-6
        ),
        "a 5 degree step was admitted on a 0.1 s gap in link time, or its span read link time: {:?}",
        out.tripped
    );
}

/// The first tick the board is on takes the board's measured pose (`follow_truth`): extrapolated to the plant's clock, link time, from
/// the STATUS samples (which carry the board's own clock). `t` is only the tag the pose is sent under. So the pose does not move with
/// `t` and moves with `link_t` by the plant's velocity times the difference.
#[test]
fn a_measured_pose_is_sampled_at_link_time_and_sent_under_the_tag() {
    const V: f64 = 0.02; // rad per link second, every leg: the plant is moving
    let first_on = |t3: f64, link3: f64| -> [f64; LEGS] {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
        let plant = |tau: f64| -> [f64; LEGS] { std::array::from_fn(|i| q0[i] + V * tau) };
        // two samples while OFF give the estimator the velocity, then the board turns on
        for (k, state) in [BoardState::Off, BoardState::Off].into_iter().enumerate() {
            let tau = (k as f64 + 1.0) * DT;
            eng.step(TickInput {
                t: tau,
                link_t: tau,
                link_up: true,
                status: Some(make_status(k as u16, state, tau, plant(tau))),
                emergency_stop: false,
            });
        }
        let tau3 = 3.0 * DT;
        let out = eng.step(TickInput {
            t: t3,
            link_t: link3,
            link_up: true,
            status: Some(make_status(2, BoardState::On, tau3, plant(tau3))),
            emergency_stop: false,
        });
        out.send_q.unwrap()
    };
    let base = first_on(3.0 * DT, 3.0 * DT);
    // the tag moves (a 1 s offset of protocol time alone): the pose does not
    let moved_tag = first_on(3.0 * DT + 1.0, 3.0 * DT);
    for i in 0..LEGS {
        assert!(
            (moved_tag[i] - base[i]).abs() < 1e-12,
            "leg {i}: the pose followed the tag"
        );
    }
    // the plant's clock moves by 10 ms: the pose moves by the plant's velocity over it. The clock model keeps the uplink latency as a
    // leaky minimum (`ClockModel::sample`: it rises by `rise` per second of link time between samples), so the shift is applied less
    // that rise over the 10 ms plus one tick; the bound is the plant's velocity times that (a thousandth of the 2e-4 rad shift).
    let tol = V * sp2_core::fw_cfg::RISE * (0.01 + DT);
    let later = first_on(3.0 * DT, 3.0 * DT + 0.01);
    for i in 0..LEGS {
        let d = later[i] - base[i];
        assert!(
            (d - V * 0.01).abs() < tol,
            "leg {i}: moved {d:e} rad for 10 ms of link time, the plant moves {:e} (tol {tol:e})",
            V * 0.01
        );
    }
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

/// Runs a pose stream to `z` on tags `spacings` apart (cycled), `ticks` ticks, and returns the engine's spacing violations and the farthest
/// the setpoint's z went past `z` (the filter must stop at the target, whatever the spacing, as long as it lies in the declared window).
fn stream_on_spacings(z: f64, spacings: &[f64], ticks: usize) -> (u64, f64, bool) {
    let (mut eng, mut q, mut seq, t0) = on_at_rest();
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        exposure_s: None,
        pose: [0.0, 0.0, z, 0.0, 0.0, 0.0],
        expires_at: t0 + 100.0,
    }));
    let (mut t, mut worst) = (t0, f64::MIN);
    let (mut out, mut tripped) = (None, false);
    for k in 0..ticks {
        t += spacings[k % spacings.len()];
        let o = go(&mut eng, t, t, &mut seq, &mut q);
        worst = worst.max(o.pose[2] - z);
        tripped |= o.tripped.is_some();
        out = Some(o);
    }
    (out.unwrap().spacing_violations, worst, tripped)
}

/// The window the pose filter's stops are planned for is the loop's own (`tag_grid::filter_spacing_window`): half a period to
/// `FILTER_DT_MAX_S`. Tags anywhere in it, in any order, are no violation, and the stream stops at its target.
#[test]
fn tags_anywhere_in_the_loops_window_are_no_spacing_violation_and_the_stream_stops_at_its_target() {
    for (name, spacings) in [
        ("the grid", vec![DT]),
        ("half a period and a period", vec![DT / 2.0, DT]),
        (
            "a period and the longest span",
            vec![DT, FILTER_DT_MAX_S, DT],
        ),
        (
            "half a period, then the longest span",
            vec![DT / 2.0, FILTER_DT_MAX_S],
        ),
    ] {
        let (violations, past, _) = stream_on_spacings(0.5, &spacings, 4000);
        assert_eq!(violations, 0, "{name}: spacings in the window were counted");
        assert!(
            past <= 1e-6,
            "{name}: the setpoint passed the target by {past:.3e} mm"
        );
    }
}

/// A tag spacing the loop's pacing never makes (a gap over the longest span, a step under half a period) is counted once per step, where the
/// telemetry shows it: the filter is stepped at the tags' spacing (what the board reads), not at one period.
///
/// Two of them in one run: a short step, then a gap, count both. A gap, then a short step, count one: the 40 ms gap is stepped as 25 ms
/// (`FILTER_DT_MAX_S`) while the tag moved 40 ms, so the board reads the jump the guard exists for (trace of the run: `Accel` on leg 0,
/// 8015 deg/s^2, at the gap's tick) and the engine halts; after the trip no step is taken, so the short step after it is no step to count.
#[test]
fn a_tag_spacing_outside_the_window_is_counted_once_per_step() {
    let around = |first: f64, second: f64| -> Vec<f64> {
        std::iter::once(DT)
            .cycle()
            .take(30)
            .chain([first])
            .chain(std::iter::once(DT).cycle().take(10))
            .chain([second])
            .chain(std::iter::once(DT).cycle().take(200))
            .collect()
    };
    let run = |spacings: Vec<f64>| stream_on_spacings(20.0, &spacings, spacings.len());
    let (gap, short) = (0.040, 0.3 * DT);
    // (a 40 ms gap is no host stall: under FW_USB_QUIET_S; the stream is still moving at each, a stream at rest takes no step that matters)
    for (name, spacings, want) in [
        ("a 40 ms gap alone", around(gap, DT), (1, true)),
        ("a 0.3 period step alone", around(short, DT), (1, false)),
        ("a short step, then a gap", around(short, gap), (2, true)),
        ("a gap, then a short step", around(gap, short), (1, true)),
    ] {
        let (violations, _, tripped) = run(spacings);
        assert_eq!((violations, tripped), want, "{name}");
    }
}

/// A pose stream on tags that are not on the grid (1.568 / 0.9 ms pairs, 1.9 / 0.6 / 1.25 ms: the loop's jitter) must not read as a crank
/// acceleration the stream does not have. The filter is stepped at the tags' own spacing, the one the guard and the board divide by;
/// stepped at a fixed `1/rate` a uniform crank step over a gap and a half-gap reads as 5000+ deg/s^2 on a swing the cranks need ~15 deg/s^2
/// for (33825: a Follow roll 0-12 deg at 0.5 Hz tripped main's daemon at 6291; on main this test trips `Accel` at tick 127 and 58 on leg 4,
/// 5077 and 5220 deg/s^2; max-physical-lab/stewart-platform-2-0#1505).
#[test]
fn a_swing_on_jittered_tags_is_no_accel_trip() {
    for (name, spacings) in [
        ("the grid", vec![DT]),
        ("1.568 / 0.9 ms", vec![1.568e-3, 0.9e-3]),
        ("1.9 / 0.6 / 1.25 ms", vec![1.9e-3, 0.6e-3, 1.25e-3]),
    ] {
        let (mut eng, mut q, mut seq, t0) = on_at_rest();
        let mut t = t0;
        for k in 0..20000usize {
            t += spacings[k % spacings.len()];
            let roll = 6.0 * (1.0 - (TAU * 0.5 * (t - t0)).cos());
            assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
                exposure_s: None,
                pose: [0.0, 0.0, 0.0, roll, 0.0, 0.0],
                expires_at: t + 1.0,
            }));
            let o = go(&mut eng, t, t, &mut seq, &mut q);
            assert!(o.tripped.is_none(), "{name}: tick {k}: {:?}", o.tripped);
        }
    }
}
