use rtcore::AXES;
use rtcore::ZERO_POSE;
use rtcore::engine::MachineState;
use rtcore::wire::*;
use rtdaemon::os_rt::HubClass;
use rtdaemon::protocol::*;
use rtdaemon::rawlog::SEGMENT_BYTES;
use rtdaemon::serial_io::SerialConfig;
use rtdaemon::{DaemonOptions, run_daemon};
use std::fs;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use super::harness::*;

#[test]
fn daemon_drives_fake_g474_and_brakes_on_client_eof() {
    exercise_daemon(false);
}

#[test]
fn daemon_stops_sending_targets_while_the_board_status_stream_is_behind() {
    exercise_daemon(true);
}

fn exercise_daemon(slow_status: bool) {
    let _turn = daemon_turn();
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let (master_fd, slave_path) = open_pty();
    let sock_path =
        std::env::temp_dir().join(format!("sp2-e2e-{}-{slow_status}.sock", std::process::id()));
    let _ = fs::remove_file(&sock_path);

    let serial_cfg = SerialConfig {
        device: slave_path,
        expected_fw: Some(0xDEAD_BEEF),
        addr: [1, 2, 3, 4, 5, 6],
        sign: [1, 1, 1, 1, 1, 1],
        turns: [0; AXES],
        current: [CURRENT_DEFAULT; AXES],
        q_ref: None,
        adoptable: Vec::new(),
        link_timeout_s: 0.2,
    };
    let want_crc = serial_cfg.expected_crc();

    let board_stop = Arc::new(AtomicBool::new(false));
    let targets_seen = Arc::new(AtomicUsize::new(0));
    let stops_seen = Arc::new(AtomicUsize::new(0));
    let lag_status = Arc::new(AtomicBool::new(false));
    let lagged_statuses = Arc::new(AtomicUsize::new(0));

    // Fake G474 board thread on master_fd.
    let b_stop = Arc::clone(&board_stop);
    let b_tgts = Arc::clone(&targets_seen);
    let b_stops = Arc::clone(&stops_seen);
    let b_lag = Arc::clone(&lag_status);
    let b_lagged = Arc::clone(&lagged_statuses);
    let board_handle = thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut state = BoardState::Off;
        let mut q_cur = q0;
        let mut seq: u16 = 0;
        let mut tgt: u16 = 0;
        let mut ack: u16 = 0;
        let mut stamp = 0.0;
        let mut buf = [0u8; 2048];
        while !b_stop.load(Ordering::Relaxed) {
            let now = origin.elapsed().as_secs_f64();
            // Read any frames from sp2-daemon.
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n > 0 {
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        unsafe {
                            libc::write(master_fd, a.as_ptr().cast(), a.len());
                        }
                    }
                    match msg {
                        WireMsg::Target(t) => {
                            tgt = tgt.wrapping_add(1);
                            b_tgts.fetch_add(1, Ordering::Relaxed);
                            if state == BoardState::On {
                                q_cur = t.q;
                            }
                        }
                        WireMsg::Power(p) => {
                            ack = p.seq;
                            match p.action {
                                PowerAction::Enable => state = BoardState::On,
                                PowerAction::Stop => {
                                    state = BoardState::Stopped;
                                    b_stops.fetch_add(1, Ordering::Relaxed);
                                }
                                PowerAction::Release => state = BoardState::Off,
                                _ => {}
                            }
                            let rep = encode(&WireMsg::Reply(Reply {
                                seq: p.seq,
                                ok: true,
                                text: String::new(),
                            }))
                            .unwrap();
                            unsafe {
                                libc::write(master_fd, rep.as_ptr().cast(), rep.len());
                            }
                        }
                        _ => {}
                    }
                }
            }
            // Emit STATUS at ~400-800 Hz.
            if b_lag.load(Ordering::Relaxed) {
                // The reader consumes a backlog: STATUS arrive at the usual cadence,
                // but their production clock advances much more slowly.
                stamp += 0.000_001;
                b_lagged.fetch_add(1, Ordering::Relaxed);
            } else {
                stamp = now;
            }
            seq = seq.wrapping_add(1);
            let st = encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [stamp; AXES],
                    q: q_cur,
                    state,
                    drives: [if state == BoardState::On {
                        DriveState::On
                    } else {
                        DriveState::Off
                    }; AXES],
                    fault: None,
                    clearable: false,
                    now: stamp,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 0xDEAD_BEEF,
                cfg: want_crc,
                tgt,
                ack,
                qok: QOK_ALL,
            }))
            .unwrap();
            unsafe {
                libc::write(master_fd, st.as_ptr().cast(), st.len());
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
    });

    let daemon_shutdown = Arc::new(AtomicBool::new(false));
    let d_sh = Arc::clone(&daemon_shutdown);
    let d_sock = sock_path.clone();
    let daemon_handle = thread::spawn(move || {
        let _ = run_daemon(
            DaemonOptions {
                sock_path: d_sock,
                serial: serial_cfg,
                ik,
                lash: None,
                rate_hz: 400.0,
                clock: None,
                raw_base: raw_base_in(),
                raw_segment_bytes: SEGMENT_BYTES,
                hub: HubClass::Default,
                limits: None,
            },
            d_sh,
        );
    });

    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();

    // Send Power(enable) and wait for reply + telemetry showing MachineState::On.
    let cmd = serde_json::to_vec(&IpcCommand::Power {
        id: 1,
        action: "enable".to_string(),
        leg: None,
    })
    .unwrap();
    write_ipc_frame(&mut stream, KIND_JSON_CMD, &cmd).unwrap();

    let mut enabled_reply = false;
    let mut saw_on_telem = false;
    // Judged on the reply, not on one try inside 3 s: a loaded runner starves the board thread past the
    // status freshness bound and the daemon refuses the enable until the stream is fresh again, so a
    // refusal is answered with the enable resent.
    let deadline = Instant::now() + Duration::from_secs(30);
    while Instant::now() < deadline && !(enabled_reply && saw_on_telem) {
        if let Ok((kind, payload)) = read_ipc_frame(&mut stream) {
            match kind {
                KIND_JSON_EVENT => {
                    let ev: IpcEvent = serde_json::from_slice(&payload).unwrap();
                    match ev {
                        IpcEvent::Reply {
                            id: 1, ok: true, ..
                        } => enabled_reply = true,
                        IpcEvent::Reply {
                            id: 1, ok: false, ..
                        } if !enabled_reply => {
                            write_ipc_frame(&mut stream, KIND_JSON_CMD, &cmd).unwrap();
                        }
                        _ => {}
                    }
                }
                KIND_BIN_TELEMETRY => {
                    let snap = TelemetrySnapshot::from_bytes(&payload).unwrap();
                    if snap.state == MachineState::On {
                        saw_on_telem = true;
                    }
                }
                _ => {}
            }
        }
    }
    assert!(enabled_reply, "did not receive enable reply");
    assert!(saw_on_telem, "did not reach MachineState::On");

    // Let daemon stream TARGET frames: judged on five having arrived, not on a 50 ms sleep having been
    // long enough for the daemon and the board to write them.
    let targets_deadline = Instant::now() + Duration::from_secs(10);
    while targets_seen.load(Ordering::Relaxed) < 5 && Instant::now() < targets_deadline {
        thread::sleep(Duration::from_millis(5));
    }
    assert!(
        targets_seen.load(Ordering::Relaxed) >= 5,
        "expected >= 5 TARGET frames while On"
    );

    let (stale_targets, braked_while_behind) = if slow_status {
        let stops_before = stops_seen.load(Ordering::Relaxed);
        lag_status.store(true, Ordering::Relaxed);
        thread::sleep(Duration::from_millis(175));
        let before = targets_seen.load(Ordering::Relaxed);
        let statuses_before = lagged_statuses.load(Ordering::Relaxed);
        thread::sleep(Duration::from_millis(65));
        let arrived = lagged_statuses.load(Ordering::Relaxed) - statuses_before;
        assert!(arrived >= 10, "the board must still be sending STATUS");
        (
            targets_seen.load(Ordering::Relaxed) - before,
            stops_seen.load(Ordering::Relaxed) > stops_before,
        )
    } else {
        (0, false)
    };

    // On a healthy session, EOF itself must cause an immediate POWER(stop). Judged on the stop
    // arriving; the bound only ends a stop that never comes, at the same order as the TARGET
    // wait above, so a loaded runner's scheduling delay is not read as a missing stop (#1688:
    // 500 ms failed that way while fixing #1681, job 41415).
    let stops_before = stops_seen.load(Ordering::Relaxed);
    drop(stream);
    let stop_deadline = Instant::now() + Duration::from_secs(10);
    while !slow_status
        && Instant::now() < stop_deadline
        && stops_seen.load(Ordering::Relaxed) == stops_before
    {
        thread::sleep(Duration::from_millis(5));
    }
    assert!(
        slow_status || stops_seen.load(Ordering::Relaxed) > stops_before,
        "client EOF did not trigger POWER(stop) on G474"
    );

    daemon_shutdown.store(true, Ordering::Release);
    board_stop.store(true, Ordering::Release);
    daemon_handle.join().unwrap();
    board_handle.join().unwrap();
    let _ = fs::remove_file(&sock_path);
    assert_eq!(stale_targets, 0, "received TARGETs while STATUS were stale");
    assert!(
        !slow_status || braked_while_behind,
        "stale STATUS did not trigger Stop"
    );
}

/// Enable is refused while the board's status stream is behind. The stale status still reaches the host with no valid leg
/// (qok 0), and no POWER(enable) frame reaches the board: the refusal holds, and the stale snapshot is published (#1278).
#[test]
fn enable_is_refused_while_the_board_status_stream_is_behind() {
    let _turn = daemon_turn();
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let (master_fd, slave_path) = open_pty();
    let sock_path =
        std::env::temp_dir().join(format!("sp2-e2e-enable-{}.sock", std::process::id()));
    let _ = fs::remove_file(&sock_path);

    let serial_cfg = SerialConfig {
        device: slave_path,
        expected_fw: Some(0xDEAD_BEEF),
        addr: [1, 2, 3, 4, 5, 6],
        sign: [1, 1, 1, 1, 1, 1],
        turns: [0; AXES],
        current: [CURRENT_DEFAULT; AXES],
        q_ref: None,
        adoptable: Vec::new(),
        link_timeout_s: 0.2,
    };
    let want_crc = serial_cfg.expected_crc();

    let board_stop = Arc::new(AtomicBool::new(false));
    let lag_status = Arc::new(AtomicBool::new(false));
    let enables_seen = Arc::new(AtomicUsize::new(0));
    let b_stop = Arc::clone(&board_stop);
    let b_lag = Arc::clone(&lag_status);
    let b_enables = Arc::clone(&enables_seen);
    let board_handle = thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut ack: u16 = 0;
        let mut stamp = 0.0;
        let mut buf = [0u8; 2048];
        while !b_stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n > 0 {
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        unsafe {
                            libc::write(master_fd, a.as_ptr().cast(), a.len());
                        }
                    }
                    if let WireMsg::Power(p) = msg {
                        if matches!(p.action, PowerAction::Enable) {
                            b_enables.fetch_add(1, Ordering::Relaxed);
                        }
                        ack = p.seq;
                        let rep = encode(&WireMsg::Reply(Reply {
                            seq: p.seq,
                            ok: true,
                            text: String::new(),
                        }))
                        .unwrap();
                        unsafe {
                            libc::write(master_fd, rep.as_ptr().cast(), rep.len());
                        }
                    }
                }
            }
            // The device stamp keeps up with the wall clock until the test lags it, then advances far more slowly.
            if b_lag.load(Ordering::Relaxed) {
                stamp += 0.000_001;
            } else {
                stamp = origin.elapsed().as_secs_f64();
            }
            seq = seq.wrapping_add(1);
            let st = encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [stamp; AXES],
                    q: q0,
                    state: BoardState::Off,
                    drives: [DriveState::Off; AXES],
                    fault: None,
                    clearable: false,
                    now: stamp,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 0xDEAD_BEEF,
                cfg: want_crc,
                tgt: 0,
                ack,
                qok: QOK_ALL,
            }))
            .unwrap();
            unsafe {
                libc::write(master_fd, st.as_ptr().cast(), st.len());
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
    });

    let daemon_shutdown = Arc::new(AtomicBool::new(false));
    let d_sh = Arc::clone(&daemon_shutdown);
    let d_sock = sock_path.clone();
    let (result_tx, result_rx) = std::sync::mpsc::channel();
    let daemon_handle = thread::spawn(move || {
        // The result is kept, so a daemon that never binds says why instead of only timing out the connect.
        let res = run_daemon(
            DaemonOptions {
                sock_path: d_sock,
                serial: serial_cfg,
                ik,
                lash: None,
                rate_hz: 400.0,
                clock: None,
                raw_base: raw_base_in(),
                raw_segment_bytes: SEGMENT_BYTES,
                hub: HubClass::Default,
                limits: None,
            },
            d_sh,
        );
        let _ = result_tx.send(res);
    });

    let client = try_connect_until(&sock_path, CONNECT_BUDGET);
    let daemon_result = result_rx.try_recv();
    assert!(
        client.is_some(),
        "connect to sp2-daemon unix socket; daemon result: {daemon_result:?}"
    );
    let mut stream = client.unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(3)),
        "the link did not come up"
    );

    // Past the 100 ms freshness bound the stream is behind. Each stale status still reaches the host, with no valid leg.
    lag_status.store(true, Ordering::Relaxed);
    let deadline = Instant::now() + Duration::from_secs(2);
    let mut no_valid_leg = false;
    while Instant::now() < deadline && !no_valid_leg {
        if let Ok((kind, payload)) = read_ipc_frame(&mut stream)
            && kind == KIND_BIN_TELEMETRY
        {
            let snap = TelemetrySnapshot::from_bytes(&payload).unwrap();
            no_valid_leg = snap.flags & 1 != 0 && snap.qok == 0;
        }
    }
    assert!(
        no_valid_leg,
        "a stale status did not reach the host with qok 0"
    );

    let cmd = serde_json::to_vec(&IpcCommand::Power {
        id: 1,
        action: "enable".to_string(),
        leg: None,
    })
    .unwrap();
    write_ipc_frame(&mut stream, KIND_JSON_CMD, &cmd).unwrap();
    let refusal = await_event(
        &mut stream,
        |ev| matches!(ev, IpcEvent::Reply { id: 1, .. }),
        Duration::from_secs(2),
    );
    assert!(
        matches!(&refusal, Some(IpcEvent::Reply { ok: false, text, .. }) if text.contains("too old to enable")),
        "Enable was not refused for a stale status stream"
    );
    thread::sleep(Duration::from_millis(50));
    assert_eq!(
        enables_seen.load(Ordering::Relaxed),
        0,
        "a refused Enable reached the board"
    );

    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    board_stop.store(true, Ordering::Release);
    daemon_handle.join().unwrap();
    board_handle.join().unwrap();
    let _ = fs::remove_file(&sock_path);
}
