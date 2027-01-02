use std::io::Read;

use rtcore::wire::*;
use rtdaemon::protocol::*;
use std::fs;
use std::os::unix::net::UnixStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, mpsc};
use std::thread;
use std::time::{Duration, Instant};

use rtcore::AXES;
use rtdaemon::os_rt::HubClass;
use rtdaemon::rawlog::{DOWN, HEADER_LEN, SEGMENT_BYTES, UP};
use rtdaemon::serial_io::SerialConfig;
use rtdaemon::{DaemonOptions, run_daemon};

use super::harness::*;

/// The records of one raw segment as `(link time, direction, payload)`, read the way `linklog.py` reads them.
fn raw_records(mut data: &[u8]) -> Vec<(f64, u8, Vec<u8>)> {
    let mut out = Vec::new();
    while data.len() >= HEADER_LEN {
        let t = f64::from_le_bytes(data[0..8].try_into().unwrap());
        let direction = data[8];
        let n = u32::from_le_bytes(data[9..13].try_into().unwrap()) as usize;
        let rest = &data[HEADER_LEN..];
        assert!(rest.len() >= n, "a truncated record in the raw segment");
        out.push((t, direction, rest[..n].to_vec()));
        data = &rest[n..];
    }
    assert!(data.is_empty(), "trailing bytes after the last raw record");
    out
}

/// The up bytes a still-open segment `.part` already holds: complete records only, so a writer caught mid-record counts
/// only what is whole. A missing segment holds 0.
fn up_bytes_recorded(part: &std::path::Path) -> usize {
    let data = fs::read(part).unwrap_or_default();
    let (mut at, mut up) = (0usize, 0usize);
    while data.len() - at >= HEADER_LEN {
        let n = u32::from_le_bytes(data[at + 9..at + 13].try_into().unwrap()) as usize;
        if data.len() - at < HEADER_LEN + n {
            break;
        }
        if data[at + 8] == UP {
            up += n;
        }
        at += HEADER_LEN + n;
    }
    up
}

#[test]
fn the_raw_log_holds_every_byte_that_crossed_the_serial_link() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    // The board writes 100 STATUS frames (about 0.25 s at 2 ms apiece) after the link is up and goes quiet: what the daemon reads is
    // then a whole, known stream, and the log must hold all of it, not a prefix.
    let ((board, board_stop, daemon, daemon_shutdown), board_mark) =
        start_raw_logged_daemon_finite(&dir, SEGMENT_BYTES, Some(100));
    // A client of a loaded machine: it comes well after the time the finite count takes (#1896).
    thread::sleep(Duration::from_millis(600));
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(5)),
        "the link never came up"
    );
    board_mark.linked.store(true, Ordering::Relaxed);
    // Judged on the drain, not on a sleep: the board has finished its stream and the tap's segment file holds every byte
    // it wrote, so the daemon has read the last of it (#1688: a 1 s sleep failed under load, job 41415, with the serial
    // thread still behind). The bound only ends a drain that never completes.
    let part = dir.join("link.jsonl.raw.0.part");
    let drain_deadline = Instant::now() + Duration::from_secs(30);
    while !(board_mark.finished.load(Ordering::Relaxed)
        && up_bytes_recorded(&part) == board_mark.written.load(Ordering::Relaxed))
        && Instant::now() < drain_deadline
    {
        thread::sleep(Duration::from_millis(10));
    }
    assert!(
        board_mark.finished.load(Ordering::Relaxed)
            && up_bytes_recorded(&part) == board_mark.written.load(Ordering::Relaxed),
        "the daemon did not drain the board's stream within 30 s: finished={}, the segment holds {} up bytes of the {} written",
        board_mark.finished.load(Ordering::Relaxed),
        up_bytes_recorded(&part),
        board_mark.written.load(Ordering::Relaxed)
    );
    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    let (written, received) = board.join().unwrap();

    // The daemon seals its segments when it stops: segment 0 is `<base>.0.gz`, gzip of the raw bytes.
    let sealed = dir.join("link.jsonl.raw.0.gz");
    let packed = fs::read(&sealed).expect("the daemon wrote no link.jsonl.raw.0.gz");
    let mut data = Vec::new();
    flate2::read::GzDecoder::new(&packed[..])
        .read_to_end(&mut data)
        .unwrap();
    let records = raw_records(&data);
    let up: Vec<u8> = records
        .iter()
        .filter(|r| r.1 == UP)
        .flat_map(|r| r.2.clone())
        .collect();
    let down: Vec<u8> = records
        .iter()
        .filter(|r| r.1 == DOWN)
        .flat_map(|r| r.2.clone())
        .collect();
    assert!(
        !up.is_empty() && !down.is_empty(),
        "the raw segment holds {} records, not both directions",
        records.len()
    );
    // Up: the board's whole stream is in the log, byte for byte (a prefix would pass a tap that stopped recording). Down: the daemon
    // records a write before it is made, so every byte the board received is in the log, and the log may hold more.
    assert_eq!(
        up.len(),
        written.len(),
        "the up records hold {} bytes of the {} the board wrote",
        up.len(),
        written.len()
    );
    assert!(
        up == written,
        "the up records are not the bytes the board wrote"
    );
    assert!(
        down.starts_with(&received),
        "the down records miss bytes the board received"
    );
    assert!(
        records.iter().all(|r| r.0.is_finite()),
        "a record carries no link time"
    );
    fs::remove_dir_all(&dir).unwrap();
}

/// The daemon is the one that asks the ESP for the ranges the moving-gyro alarm reads at and for the stream (#1617): once as the connection
/// begins, not again before the retry while the board has not answered.
#[test]
fn a_connected_daemon_asks_the_esp_for_the_imu_ranges_and_the_stream_once() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon(&dir);
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(5)),
        "the link never came up"
    );
    thread::sleep(Duration::from_millis(1000));
    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    let (_, received) = board.join().unwrap();
    let asks: Vec<String> = Decoder::new()
        .feed(&received)
        .into_iter()
        .filter_map(|m| match m {
            WireMsg::Aux(a) => Some(a.text),
            _ => None,
        })
        .collect();
    assert_eq!(asks, ["imu cfg 1 1 3", "imu 200"], "in one second");
    fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_client_that_connects_late_is_told_the_raw_segment_it_missed() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon(&dir);
    // Segment 0 opened when the daemon started: no client was connected to hear it.
    thread::sleep(Duration::from_millis(300));
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    let anchor = await_json_event(
        &mut stream,
        |ev| ev["event"] == "raw_segment" && ev["segment"] == 0,
        Duration::from_secs(3),
    )
    .expect("no raw_segment for segment 0 reached the client that connected late");
    // The anchor pairs the link time with the wall clock at the same instant (clock: None, so the link time is the daemon's
    // own clock and its scale is 1).
    assert!(anchor["t"].as_f64().is_some_and(f64::is_finite));
    assert!(anchor["mono"].as_f64().is_some_and(f64::is_finite));
    assert!(
        anchor["wall"].as_f64().is_some_and(|w| w > 1.6e9),
        "wall is not epoch seconds: {anchor}"
    );
    assert_eq!(anchor["scale"].as_f64(), Some(1.0), "{anchor}");
    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    let _ = board.join();
    fs::remove_dir_all(&dir).unwrap();
}

/// The segment numbers of the next `n` raw_segment events on `stream`, in the order they arrive.
fn await_raw_segments(stream: &mut UnixStream, n: usize, within: Duration) -> Vec<u64> {
    let deadline = Instant::now() + within;
    let mut segments = Vec::new();
    while segments.len() < n && Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_JSON_EVENT
        {
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            if ev["event"] == "raw_segment" {
                segments.push(
                    ev["segment"]
                        .as_u64()
                        .expect("a raw_segment without a segment"),
                );
            }
        }
    }
    segments
}

#[test]
fn a_connected_client_hears_each_new_raw_segment_and_a_later_one_hears_them_all() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    // Segments rotate every 2 KiB, so the link's own traffic opens segment after segment while a client is connected.
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon_rotating(&dir, 2048);
    let mut live = connect_when_listening(&sock_path);
    live.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
    assert_eq!(
        await_raw_segments(&mut live, 3, Duration::from_secs(10)),
        vec![0, 1, 2],
        "a connected client must hear every segment once, in order, from the first"
    );
    drop(live);
    // A client that connects after the first left is told the segments from the first on, then the new ones.
    let mut later = connect_when_listening(&sock_path);
    later
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    let heard = await_raw_segments(&mut later, 4, Duration::from_secs(10));
    assert!(
        heard.len() == 4 && heard.windows(2).all(|w| w[1] == w[0] + 1) && heard[0] == 0,
        "a late client must hear 0, 1, 2, … with no gap: {heard:?}"
    );
    drop(later);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    let _ = board.join();
    fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_raw_log_that_fails_to_write_tells_the_client_why_and_counts_what_it_drops() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon_rotating(&dir, 2048);
    let mut client = connect_when_listening(&sock_path);
    client
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    // Segment 0 is open. With its folder gone the next segment cannot open, so the log fails at its rotation. (Not a read-only
    // folder: root, which a container's tests run as, writes into one.)
    assert_eq!(
        await_raw_segments(&mut client, 1, Duration::from_secs(10)),
        vec![0]
    );
    let gone = dir.with_extension("gone");
    fs::rename(&dir, &gone).unwrap();
    let failed = await_json_event(
        &mut client,
        |ev| ev["event"] == "raw_failed",
        Duration::from_secs(10),
    );
    let dropped = await_json_event(
        &mut client,
        |ev| ev["event"] == "raw_dropped" && ev["dropped"].as_u64().is_some_and(|n| n > 0),
        Duration::from_secs(10),
    );
    fs::rename(&gone, &dir).unwrap();
    drop(client);
    daemon_shutdown.store(true, Ordering::Release);
    daemon.join().unwrap().unwrap();
    board_stop.store(true, Ordering::Release);
    let _ = board.join();
    let failed = failed.expect("a raw log that stopped writing was never reported to the client");
    assert_eq!(failed["errors"].as_u64(), Some(1), "{failed}");
    assert!(
        failed["reason"].as_str().is_some_and(|r| !r.is_empty()),
        "the failure came without its reason: {failed}"
    );
    let dropped =
        dropped.expect("the records a stopped raw log dropped were never counted to the client");
    assert!(
        dropped["dropped"].as_u64().unwrap() >= failed["dropped"].as_u64().unwrap(),
        "the drop count went back: {dropped} after {failed}"
    );
    fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_raw_log_that_cannot_be_opened_stops_the_daemon_at_start() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    // A file where the raw log's folder must be: the log cannot be opened.
    let blocker = dir.join("blocked");
    fs::write(&blocker, b"not a folder").unwrap();
    let shutdown = Arc::new(AtomicBool::new(false));
    let d_sh = Arc::clone(&shutdown);
    let ik = symmetric_ik();
    let opts = DaemonOptions {
        sock_path: dir.join("daemon.sock"),
        serial: SerialConfig {
            device: "/dev/sp2-no-such-port".to_string(),
            expected_fw: None,
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1, 1, 1, 1, 1, 1],
            turns: [0; AXES],
            current: [CURRENT_DEFAULT; AXES],
            q_ref: None,
            adoptable: Vec::new(),
            link_timeout_s: 0.2,
        },
        ik,
        lash: None,
        rate_hz: 400.0,
        clock: None,
        raw_base: Some(blocker.join("link.jsonl.raw")),
        raw_segment_bytes: SEGMENT_BYTES,
        hub: HubClass::Default,
        limits: None,
    };
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let _ = tx.send(run_daemon(opts, d_sh));
    });
    let outcome = rx.recv_timeout(Duration::from_secs(5));
    shutdown.store(true, Ordering::Release);
    let res = outcome.expect("the daemon kept running with no raw log");
    assert!(res.is_err(), "the daemon started with no raw log");
    fs::remove_dir_all(&dir).unwrap();
}
