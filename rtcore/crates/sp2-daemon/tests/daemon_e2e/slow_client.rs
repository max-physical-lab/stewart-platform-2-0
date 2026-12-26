use super::harness::*;
use sp2_daemon::protocol::*;
use std::fs;
use std::io::Write;
use std::sync::atomic::Ordering;
use std::thread;
use std::time::{Duration, Instant};

/// A host that reads nothing fills its socket, and a telemetry write then misses its 20 ms deadline. The daemon used to drop
/// the client there: the host read EOF, its session died and the machine braked (#1328). A live client keeps its session.
#[test]
fn a_slow_but_live_client_keeps_its_session_when_its_socket_stalls() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon(&dir);
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(5)),
        "the link never came up"
    );
    // The host reads nothing for 2 s: the daemon's telemetry writes stall past their deadline.
    thread::sleep(Duration::from_secs(2));
    // It reads again. The session must still be open, and telemetry must still arrive.
    let mut telemetry = 0;
    let mut closed = None;
    let until = Instant::now() + Duration::from_secs(2);
    while Instant::now() < until {
        match read_ipc_frame(&mut stream) {
            Ok((kind, _)) if kind == KIND_BIN_TELEMETRY => telemetry += 1,
            Ok(_) => {}
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                ) => {}
            Err(e) => {
                closed = Some(e.to_string());
                break;
            }
        }
    }
    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    board.join().unwrap();
    fs::remove_dir_all(&dir).unwrap();
    assert!(
        closed.is_none(),
        "the daemon closed a live client after its socket stalled: {closed:?}"
    );
    assert!(
        telemetry > 0,
        "no telemetry reached the client after its socket stalled"
    );
}

/// A client that reads nothing for 2 s misses telemetry, and the daemon says how much once it reads again: the loss is counted
/// per client and shows up as a `telemetry_dropped` event, never silent (#1328, rule 13).
#[test]
fn a_client_that_stopped_reading_is_told_how_many_telemetry_frames_it_missed() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon(&dir);
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(5)),
        "the link never came up"
    );
    thread::sleep(Duration::from_secs(2));
    let told = await_json_event(
        &mut stream,
        |ev| ev["event"] == "telemetry_dropped" && ev["dropped"].as_u64().is_some_and(|n| n > 0),
        Duration::from_secs(5),
    );
    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    board.join().unwrap();
    fs::remove_dir_all(&dir).unwrap();
    assert!(
        told.is_some(),
        "the client was never told how many telemetry frames it missed"
    );

    let mut health = Vec::new();
    let mut missed = 0;
    for event in super::lifecycle::stalled_health_stream() {
        match event {
            IpcEvent::Health(h) => health.push(h.seq),
            IpcEvent::TelemetryDropped { dropped } => missed = dropped,
            IpcEvent::EventsDropped { dropped } => assert_eq!(dropped, 0),
            _ => {}
        }
    }
    // The board sends HEALTH every tenth STATUS.
    assert!(health.windows(2).any(|p| p[1].wrapping_sub(p[0]) > 10));
    assert!(missed > 0);
}

/// What cannot be dropped is not dropped: a client whose replies pile up unread is disconnected (its queue is bounded), and the
/// next client is served. Telemetry may be dropped; a reply may not (#1328). Guards the rule the fix keeps, so it passes before
/// the fix too.
#[test]
fn a_client_whose_replies_cannot_be_queued_is_disconnected_and_the_next_client_is_served() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon(&dir);
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(5)),
        "the link never came up"
    );
    // 30 000 pings, none of their replies read: far more than the daemon's queue for one client holds.
    let mut sent = 0;
    for id in 0..30_000u64 {
        let cmd = serde_json::to_vec(&IpcCommand::Ping { id }).unwrap();
        let mut frame = Vec::new();
        write_ipc_frame(&mut frame, KIND_JSON_CMD, &cmd).unwrap();
        if stream.write_all(&frame).is_err() {
            break;
        }
        sent += 1;
    }
    // Read what reached the client until the daemon closes it.
    let mut replies = 0u64;
    let mut closed = false;
    let until = Instant::now() + Duration::from_secs(10);
    while Instant::now() < until {
        match read_ipc_frame(&mut stream) {
            Ok((kind, payload)) if kind == KIND_JSON_EVENT => {
                let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
                if ev["event"] == "reply" {
                    replies += 1;
                }
            }
            Ok(_) => {}
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                ) => {}
            Err(_) => {
                closed = true;
                break;
            }
        }
    }
    drop(stream);
    // The next client is served.
    let mut next = connect_when_listening(&sock_path);
    next.set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    let cmd = serde_json::to_vec(&IpcCommand::Ping { id: 7 }).unwrap();
    write_ipc_frame(&mut next, KIND_JSON_CMD, &cmd).unwrap();
    let pong = await_json_event(
        &mut next,
        |ev| ev["event"] == "reply" && ev["id"] == 7,
        Duration::from_secs(5),
    );
    drop(next);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    board.join().unwrap();
    fs::remove_dir_all(&dir).unwrap();
    assert!(
        closed,
        "the daemon kept a client whose replies it could not queue ({replies} of {sent} read)"
    );
    assert!(
        replies < sent,
        "every reply reached the client: its queue was not bounded"
    );
    assert!(pong.is_some(), "the next client was not served");
}

/// The 800 Hz tape of a client that reads nothing is not kept past what the daemon can hold (its ring is 2.56 s; the client's queue
/// takes tape only up to half). What the daemon throws away it counts and tells the client once the client reads again: a stalled
/// but live client keeps its session, so a silent loss would be a gap nobody knows of (#1328, rule 13).
#[test]
fn a_client_that_stopped_reading_is_told_how_many_tape_samples_it_missed() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon(&dir);
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(5)),
        "the link never came up"
    );
    // The queue takes at most 128 KiB of tape, then the ring holds 2048 more samples. At 168 bytes per sample and 400 Hz,
    // (128 KiB / TAPE_SAMPLE_BYTES + 2048) / 400 is about 7.1 s, so 13 s overflows both.
    thread::sleep(Duration::from_secs(13));
    let told = await_json_event(
        &mut stream,
        |ev| ev["event"] == "tape_dropped" && ev["dropped"].as_u64().is_some_and(|n| n > 0),
        Duration::from_secs(10),
    );
    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    board.join().unwrap();
    fs::remove_dir_all(&dir).unwrap();
    assert!(
        told.is_some(),
        "the client was never told how many tape samples it missed"
    );
}
