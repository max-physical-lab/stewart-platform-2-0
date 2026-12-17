//! #1309: the RT loop's protocol time is link time.
//!
//! A TARGET tag, a trajectory start, the engine's `t` and the tape and telemetry stamps are the clock the host and the emulator's
//! world share (`host/link/linkio.py` Clock). The loop's pacing stays on the wall clock. REAL has no clock file: its link time is
//! the wall clock, so nothing changes there, and the tests below pin that.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::TAU;
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::RingBuffer;
use sp2_core::engine::{ControlEngine, EngineCmd, MAX_TRAJ_SAMPLES, StatusSnapshot};
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};
use sp2_core::{HOST_HZ, LEGS};
use sp2_daemon::link_clock::{LinkClock, LinkTime, monotonic_s};
use sp2_daemon::os_rt::elapsed_s;
use sp2_daemon::protocol::{RtCommand, RtEvent, TapeSample, TelemetrySnapshot};
use sp2_daemon::rt_loop::{RtChannels, StagedTrajectory, run_rt_thread};
use sp2_daemon::serial_io::{RtToSerial, SerialToRt};

/// The tests that run an RT loop take turns: each one's ticks are timed against the wall clock of its own run.
static LOOP_TURN: Mutex<()> = Mutex::new(());

fn loop_turn() -> MutexGuard<'static, ()> {
    LOOP_TURN
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// The symmetric platform of `tests/daemon_e2e.rs`: the engine needs a rig, and the time base does not depend on which one.
fn symmetric_ik() -> CrankIK {
    let center = [0.0, 0.0, 180.0];
    let (r_base, r_plate, crank) = (135.0, 110.0, 80.0);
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
        let w = [base_ang.cos(), base_ang.sin(), 0.0];
        let e1 = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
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
            e2: [0.0, 0.0, 1.0],
            w,
            c: crank,
            rod,
        };
    }
    CrankIK::new(center, legs)
}

/// A link clock file as the host writes it (`host/link/linkio.py` Clock): the segment [version, link0, wall0, scale], then the
/// progress and the capacity, all zero (no progress record yet), 12 float64s in native order.
fn clock_file(name: &str, segment: [f64; 4]) -> PathBuf {
    let path = std::env::temp_dir().join(format!("sp2-rt-time-base-{}-{name}", std::process::id()));
    let bytes: Vec<u8> = segment
        .iter()
        .copied()
        .chain([0.0; 8])
        .flat_map(f64::to_ne_bytes)
        .collect();
    fs::write(&path, bytes).unwrap();
    path
}

/// Runs the RT loop on `link` for `run`. Returns the protocol time the tape carries over the wall span of the run (the ratio:
/// the link rate, when the protocol time is link time), and whether the protocol time never went back.
fn protocol_rate(link: LinkTime, run: Duration) -> (f64, bool) {
    let (_serial_in, serial_rx) = RingBuffer::<SerialToRt>::new(256);
    let (serial_tx, _serial_out) = RingBuffer::<RtToSerial>::new(256);
    let (_cmd_in, cmd_rx) = RingBuffer::<RtCommand>::new(256);
    let (_traj_in, traj_rx) = RingBuffer::<StagedTrajectory>::new(4);
    let (traj_recycle_tx, _traj_recycle_out) = RingBuffer::<StagedTrajectory>::new(8);
    let (telem_tx, _telem_out) = RingBuffer::<TelemetrySnapshot>::new(64);
    let (tape_tx, mut tape_out) = RingBuffer::<TapeSample>::new(4096);
    let (event_tx, _event_out) = RingBuffer::<RtEvent>::new(128);
    let ch = RtChannels {
        serial_rx,
        serial_tx,
        cmd_rx,
        traj_rx,
        traj_recycle_tx,
        telem_tx,
        tape_tx,
        event_tx,
    };
    let engine = ControlEngine::new(symmetric_ik(), None, HOST_HZ, 200e-6, 1.0, MAX_TRAJ_SAMPLES);
    let shutdown = Arc::new(AtomicBool::new(false));
    let (sh, estop, power_stop) = (
        Arc::clone(&shutdown),
        Arc::new(AtomicBool::new(false)),
        Arc::new(AtomicBool::new(false)),
    );
    let started = Instant::now();
    let rt = thread::spawn(move || run_rt_thread(engine, link, sh, estop, power_stop, ch));
    thread::sleep(run);
    shutdown.store(true, Ordering::Release);
    let stopped = Instant::now();
    rt.join().unwrap();
    let mut t = Vec::new();
    while let Ok(s) = tape_out.pop() {
        t.push(s.t_s);
    }
    assert!(
        t.len() > 100,
        "the loop stamped {} ticks in {run:?}",
        t.len()
    );
    let span = t[t.len() - 1] - t[0];
    let wall = (stopped - started).as_secs_f64();
    (span / wall, t.windows(2).all(|w| w[0] <= w[1]))
}

#[test]
fn with_no_clock_file_link_time_is_the_wall_clock() {
    // REAL: LinkTime::now() is elapsed_s(origin), read between two wall readings, so it is the wall clock at that instant.
    let origin = Instant::now();
    let mut link = LinkTime::new(origin, None);
    for _ in 0..2000 {
        let before = elapsed_s(origin);
        let t = link.now();
        let after = elapsed_s(origin);
        assert!(
            (before..=after).contains(&t),
            "link time {t} is outside the wall reading [{before}, {after}]"
        );
    }
}

#[test]
fn at_scale_one_with_no_progress_the_link_clock_is_the_wall_clock_it_replaces() {
    // The old mapping stamped elapsed_s(origin). The wall segment (link0 0 at the origin, scale 1, no progress) is that same line,
    // so the link clock agrees with it at every instant, to 1e-9 s. The instants are a fixed sequence, the same on every run.
    let origin_s = monotonic_s();
    let path = clock_file("scale-one", [1.0, 0.0, origin_s, 1.0]);
    let mut clock = LinkClock::open(&path).unwrap();
    let mut m = origin_s;
    let mut step = 0x2545_f491_4f6c_dd1d_u64;
    for _ in 0..1000 {
        step ^= step << 13;
        step ^= step >> 7;
        step ^= step << 17;
        m += (step % 10_000_000) as f64 * 1e-9;
        let link = clock.now_at(m).unwrap();
        let wall = m - origin_s;
        assert!(
            (link - wall).abs() <= 1e-9,
            "at {m}: link time {link} vs the wall clock {wall}"
        );
    }
    fs::remove_file(&path).unwrap();
}

#[test]
fn the_loop_stamps_its_tape_at_the_link_rate_on_a_sim_clock() {
    // SIM at scale 0.25: the host's clock runs a quarter as fast as the wall. The protocol time the loop stamps (TARGET tags,
    // trajectory starts, the engine's t) must run at that rate too, or the emulator applies the frames at the wrong plant time.
    let _turn = loop_turn();
    let scale = 0.25;
    let path = clock_file("scale-quarter", [1.0, 0.0, monotonic_s(), scale]);
    let link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
    let (rate, monotone) = protocol_rate(link, Duration::from_millis(600));
    fs::remove_file(&path).unwrap();
    assert!(monotone, "the protocol time went back");
    assert!(
        (rate - scale).abs() <= 0.05 * scale,
        "the protocol time advanced at {rate:.4} of the wall clock; the link rate is {scale}"
    );
}

#[test]
fn the_loop_stamps_its_tape_at_the_wall_rate_on_real() {
    let _turn = loop_turn();
    let link = LinkTime::new(Instant::now(), None);
    let (rate, monotone) = protocol_rate(link, Duration::from_millis(600));
    assert!(monotone, "the protocol time went back");
    assert!(
        (rate - 1.0).abs() <= 0.05,
        "on REAL the protocol time advanced at {rate:.4} of the wall clock, not 1"
    );
}

/// A board that is on and reads every leg: the engine then sends what the host commands.
fn board_on(seq: u16) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: BoardState::On,
        drives: [DriveState::On; LEGS],
        clearable: false,
        now_s: 0.0,
        off_s: f64::NAN,
        t_s: [0.0; LEGS],
        q_rad: [0.0; LEGS],
        qok: QOK_ALL,
        tgt: 0,
        ack: 0,
        cfg: 0,
        fw: 0,
        back_mask: None,
    }
}

#[test]
fn the_target_tags_run_at_the_link_rate_on_a_sim_clock() {
    // A TARGET's tag is the time the emulator applies the frame at: link time, the host's clock. At the wall rate every frame would
    // carry a tag 4x ahead of the plant at scale 0.25.
    let _turn = loop_turn();
    let scale = 0.25;
    let path = clock_file("target", [1.0, 0.0, monotonic_s(), scale]);
    let origin = Instant::now();
    let link = LinkTime::new(origin, Some(LinkClock::open(&path).unwrap()));
    let (mut serial_in, serial_rx) = RingBuffer::<SerialToRt>::new(256);
    let (serial_tx, mut serial_out) = RingBuffer::<RtToSerial>::new(4096);
    let (mut cmd_in, cmd_rx) = RingBuffer::<RtCommand>::new(256);
    let (_traj_in, traj_rx) = RingBuffer::<StagedTrajectory>::new(4);
    let (traj_recycle_tx, _traj_recycle_out) = RingBuffer::<StagedTrajectory>::new(8);
    let (telem_tx, _telem_out) = RingBuffer::<TelemetrySnapshot>::new(64);
    let (tape_tx, _tape_out) = RingBuffer::<TapeSample>::new(4096);
    let (event_tx, _event_out) = RingBuffer::<RtEvent>::new(128);
    let ch = RtChannels {
        serial_rx,
        serial_tx,
        cmd_rx,
        traj_rx,
        traj_recycle_tx,
        telem_tx,
        tape_tx,
        event_tx,
    };
    let engine = ControlEngine::new(symmetric_ik(), None, HOST_HZ, 200e-6, 1.0, MAX_TRAJ_SAMPLES);
    let shutdown = Arc::new(AtomicBool::new(false));
    let sh = Arc::clone(&shutdown);
    let rt = thread::spawn(move || {
        run_rt_thread(
            engine,
            link,
            sh,
            Arc::new(AtomicBool::new(false)),
            Arc::new(AtomicBool::new(false)),
            ch,
        )
    });
    thread::sleep(Duration::from_millis(100));
    let _ = serial_in.push(SerialToRt {
        link_up: true,
        status: Some(board_on(1)),
    });
    thread::sleep(Duration::from_millis(50));
    let _ = cmd_in.push(RtCommand {
        ipc_id: None,
        cmd: EngineCmd::SetCrankTarget {
            q: [0.0; LEGS],
            expires_at: 1e9,
        },
    });
    thread::sleep(Duration::from_millis(400));
    shutdown.store(true, Ordering::Release);
    rt.join().unwrap();
    let stopped = elapsed_s(origin);
    let mut tags = Vec::new();
    while let Ok(m) = serial_out.pop() {
        if let RtToSerial::Target { tag_s, .. } = m {
            tags.push(tag_s);
        }
    }
    assert!(tags.len() > 50, "the engine sent {} targets", tags.len());
    let last = tags[tags.len() - 1];
    fs::remove_file(&path).unwrap();
    assert!(
        (last - scale * stopped).abs() <= 0.01,
        "the last TARGET tag is {last:.4} s; link time at the stop is {:.4} s (the wall time {stopped:.4} s)",
        scale * stopped
    );
}

/// One run of the RT loop on `link`: a board on, one staged trajectory, then one StartTrajectory (ipc id 7). Returns the TARGET
/// frames the loop sent and the reply the StartTrajectory got. The caller holds `loop_turn`.
fn start_run(link: LinkTime) -> (usize, Option<bool>) {
    let (mut serial_in, serial_rx) = RingBuffer::<SerialToRt>::new(256);
    let (serial_tx, mut serial_out) = RingBuffer::<RtToSerial>::new(4096);
    let (mut cmd_in, cmd_rx) = RingBuffer::<RtCommand>::new(256);
    let (mut traj_in, traj_rx) = RingBuffer::<StagedTrajectory>::new(4);
    let (traj_recycle_tx, _traj_recycle_out) = RingBuffer::<StagedTrajectory>::new(8);
    let (telem_tx, _telem_out) = RingBuffer::<TelemetrySnapshot>::new(64);
    let (tape_tx, _tape_out) = RingBuffer::<TapeSample>::new(4096);
    let (event_tx, mut event_out) = RingBuffer::<RtEvent>::new(128);
    let ch = RtChannels {
        serial_rx,
        serial_tx,
        cmd_rx,
        traj_rx,
        traj_recycle_tx,
        telem_tx,
        tape_tx,
        event_tx,
    };
    let engine = ControlEngine::new(symmetric_ik(), None, HOST_HZ, 200e-6, 1.0, MAX_TRAJ_SAMPLES);
    let shutdown = Arc::new(AtomicBool::new(false));
    let sh = Arc::clone(&shutdown);
    let rt = thread::spawn(move || {
        run_rt_thread(
            engine,
            link,
            sh,
            Arc::new(AtomicBool::new(false)),
            Arc::new(AtomicBool::new(false)),
            ch,
        )
    });
    thread::sleep(Duration::from_millis(100));
    let _ = serial_in.push(SerialToRt {
        link_up: true,
        status: Some(board_on(1)),
    });
    thread::sleep(Duration::from_millis(50));
    let _ = traj_in.push(StagedTrajectory {
        ipc_id: 7,
        traj_id: 1,
        dt: 0.01,
        poses: vec![[0.0; LEGS]; 20],
    });
    thread::sleep(Duration::from_millis(50));
    // The loop stamps `start_t` with its own protocol time when it drains the command (rt_loop.rs), so this value is a placeholder.
    let _ = cmd_in.push(RtCommand {
        ipc_id: Some(7),
        cmd: EngineCmd::StartTrajectory { start_t: f64::NAN },
    });
    thread::sleep(Duration::from_millis(300));
    shutdown.store(true, Ordering::Release);
    rt.join().unwrap();
    let mut targets = 0;
    while let Ok(m) = serial_out.pop() {
        if let RtToSerial::Target { .. } = m {
            targets += 1;
        }
    }
    let mut reply = None;
    while let Ok(e) = event_out.pop() {
        if let RtEvent::CmdReply { id: 7, ok, .. } = e {
            reply = Some(ok);
        }
    }
    (targets, reply)
}

#[test]
fn a_clock_file_that_stops_reading_sends_no_target_and_refuses_the_start() {
    // The host truncates the clock file after the daemon opened it: every read fails, so link time is NaN. A NaN protocol time
    // must fail closed: no TARGET is sent and the trajectory start is refused.
    let _turn = loop_turn();
    let path = clock_file("truncated", [1.0, 0.0, monotonic_s(), 0.25]);
    let link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
    fs::OpenOptions::new()
        .write(true)
        .open(&path)
        .unwrap()
        .set_len(0)
        .unwrap();
    let (targets, reply) = start_run(link);
    fs::remove_file(&path).unwrap();
    assert_eq!(
        targets, 0,
        "the engine sent {targets} TARGET frames with no protocol time"
    );
    assert_eq!(
        reply,
        Some(false),
        "the StartTrajectory reply was {reply:?}; a NaN start must be refused"
    );
}

#[test]
fn the_same_run_on_a_readable_clock_starts_the_trajectory() {
    // The control for the test above: the same board, trajectory and command with the clock readable. Without it, the refusal
    // could come from the setup rather than from the clock.
    let _turn = loop_turn();
    let path = clock_file("readable", [1.0, 0.0, monotonic_s(), 0.25]);
    let link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
    let (targets, reply) = start_run(link);
    fs::remove_file(&path).unwrap();
    assert_eq!(
        reply,
        Some(true),
        "the StartTrajectory reply was {reply:?} on a readable clock"
    );
    assert!(
        targets > 0,
        "the engine sent no TARGET frame on a readable clock"
    );
}

/// E1 (#1199) on the protocol clock (#1309 (b)): the stall threshold is a gap in link time. At scale 0.25 a silence of 0.9
/// wall-seconds is 0.225 link-seconds, under the board's 0.25 quiet timeout: no stall. 1.1 wall-seconds is 0.275 link-seconds:
/// a stall. Judged on the wall clock, the 0.9 s silence would be a stall, so this test tells the two clocks apart.
#[test]
fn at_scale_quarter_a_host_stall_is_judged_on_link_time() {
    let base = monotonic_s();
    let path = clock_file("stall-scale-quarter", [1.0, 0.0, base, 0.25]);
    let mut clock = LinkClock::open(&path).unwrap();
    let mut engine =
        ControlEngine::new(symmetric_ik(), None, HOST_HZ, 200e-6, 1.0, MAX_TRAJ_SAMPLES);
    let mut link_at = |wall_s: f64| clock.now_at(base + wall_s).unwrap();
    let t0 = link_at(4.0);
    assert!(!engine.observe_clock(t0), "the first reading is no gap");
    let t1 = link_at(4.9);
    assert!(
        !engine.observe_clock(t1),
        "0.9 wall-s is 0.225 link-s at scale 0.25: not a stall"
    );
    let t2 = link_at(6.0);
    assert!(
        engine.observe_clock(t2),
        "1.1 wall-s is 0.275 link-s at scale 0.25: a stall"
    );
    fs::remove_file(&path).unwrap();
}

/// The board's view of the TARGET tags the board accepts: the peak accel in deg/s², fw_admit.c's measure
/// `|v - v_prev| / ((dt + dt_prev) / 2)` over the accepted tag gaps.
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

fn pose_cmd(z: f64, expires_at: f64) -> RtCommand {
    RtCommand {
        ipc_id: None,
        cmd: EngineCmd::SetPoseTarget {
            pose: [0.0, 0.0, z, 0.0, 0.0, 0.0],
            expires_at,
        },
    }
}

/// #1309 (blocking 1), through the RT loop: the loop hands the pose filter the plant clock's step, so at scale 0.25 the board reads
/// the designed accel on the TARGET tags. From ZERO_POSE: a 0.1 mm hold, a 100 mm/s ramp of link time, then no command: the last target expires
/// 0.05 link s after it was sent and the filter brakes. The loop's tags come from the wall clock, so the test is timed on it.
#[test]
fn a_pose_stream_at_scale_quarter_keeps_its_accel_on_the_target_tags() {
    let _turn = loop_turn();
    let scale = 0.25;
    let origin_s = monotonic_s();
    let path = clock_file("pose-quarter", [1.0, 0.0, origin_s, scale]);
    let link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
    // The clock file's segment: link time at wall reading m is scale * (m - origin_s).
    pose_stream_accel_under_limit(link, &|| scale * (monotonic_s() - origin_s));
    fs::remove_file(&path).unwrap();
}

/// REAL (no clock file): link time is the wall clock, the rate the robot runs at. The same stream, timed on the clock the loop stamps.
#[test]
fn a_pose_stream_on_real_keeps_its_accel_on_the_target_tags() {
    let _turn = loop_turn();
    let origin = Instant::now();
    pose_stream_accel_under_limit(LinkTime::new(origin, None), &|| elapsed_s(origin));
}

/// Runs the pose stream of the tests above through the RT loop on `link`, and asserts the board's accel on the TARGET tags stays
/// under the limit. `link_now` is the clock the loop runs on: the commands are timed on it. The caller holds `loop_turn`.
fn pose_stream_accel_under_limit(link: LinkTime, link_now: &dyn Fn() -> f64) {
    let (mut serial_in, serial_rx) = RingBuffer::<SerialToRt>::new(256);
    let (serial_tx, mut serial_out) = RingBuffer::<RtToSerial>::new(8192);
    let (mut cmd_in, cmd_rx) = RingBuffer::<RtCommand>::new(256);
    let (_traj_in, traj_rx) = RingBuffer::<StagedTrajectory>::new(4);
    let (traj_recycle_tx, _traj_recycle_out) = RingBuffer::<StagedTrajectory>::new(8);
    let (telem_tx, _telem_out) = RingBuffer::<TelemetrySnapshot>::new(64);
    let (tape_tx, _tape_out) = RingBuffer::<TapeSample>::new(4096);
    let (event_tx, _event_out) = RingBuffer::<RtEvent>::new(128);
    let ch = RtChannels {
        serial_rx,
        serial_tx,
        cmd_rx,
        traj_rx,
        traj_recycle_tx,
        telem_tx,
        tape_tx,
        event_tx,
    };
    let engine = ControlEngine::new(symmetric_ik(), None, HOST_HZ, 200e-6, 1.0, MAX_TRAJ_SAMPLES);
    let shutdown = Arc::new(AtomicBool::new(false));
    let sh = Arc::clone(&shutdown);
    let rt = thread::spawn(move || {
        run_rt_thread(
            engine,
            link,
            sh,
            Arc::new(AtomicBool::new(false)),
            Arc::new(AtomicBool::new(false)),
            ch,
        )
    });
    // TTL is POSE_TTL_S (host/served/rtrun.py).
    const TTL: f64 = 0.05;
    // The board reads ZERO_POSE's cranks, so the engine starts at ZERO_POSE and the 0.1 mm target below is a hold, not a move.
    let mut at_zero = board_on(1);
    at_zero.q_rad = symmetric_ik().solve(&ZERO_POSE, None, None).unwrap();
    thread::sleep(Duration::from_millis(100));
    let _ = serial_in.push(SerialToRt {
        link_up: true,
        status: Some(at_zero),
    });
    thread::sleep(Duration::from_millis(50));
    for _ in 0..50 {
        let _ = cmd_in.push(pose_cmd(0.1, link_now() + TTL));
        thread::sleep(Duration::from_millis(10));
    }
    let ramp_start = link_now();
    for _ in 0..60 {
        let z = 100.0 * (link_now() - ramp_start);
        let _ = cmd_in.push(pose_cmd(z, link_now() + TTL));
        thread::sleep(Duration::from_millis(10));
    }
    thread::sleep(Duration::from_millis(600));
    shutdown.store(true, Ordering::Release);
    rt.join().unwrap();
    let mut frames = Vec::new();
    while let Ok(m) = serial_out.pop() {
        if let RtToSerial::Target { tag_s, q } = m {
            frames.push((tag_s, q));
        }
    }
    assert!(
        frames.len() > 300,
        "the engine sent {} targets",
        frames.len()
    );
    let peak = board_peak_deg_s2(&frames);
    let limit = sp2_core::safety::accel::A_LIM;
    assert!(peak > 0.0, "the targets moved no leg");
    assert!(
        peak <= limit,
        "the TARGET tags read {peak:.0} deg/s² (a hold, a ramp and a brake), above the board's limit {limit}"
    );
}
