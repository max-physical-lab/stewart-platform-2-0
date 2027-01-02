use std::fs;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::thread;

use rtcore::AXES;
use rtcore::ZERO_POSE;
use rtcore::wire::*;
use rtdaemon::os_rt::HubClass;
use rtdaemon::rawlog::SEGMENT_BYTES;
use rtdaemon::serial_io::SerialConfig;
use rtdaemon::{DaemonOptions, run_daemon};

use super::board::{BoardMark, spawn_recording_board};
use super::{open_pty, symmetric_ik};

/// The board's thread (its written and read bytes), the board's stop flag, the daemon's thread and its shutdown flag.
pub(crate) type RawRun = (
    thread::JoinHandle<(Vec<u8>, Vec<u8>)>,
    Arc<AtomicBool>,
    thread::JoinHandle<std::io::Result<()>>,
    Arc<AtomicBool>,
);

/// A daemon over a fresh pty with a recording board, its raw log under `dir`.
pub(crate) fn start_raw_logged_daemon(dir: &std::path::Path) -> RawRun {
    start_raw_logged_daemon_with(dir, SEGMENT_BYTES, None)
}

/// As [`start_raw_logged_daemon`], with the raw log's segments rotating at `raw_segment_bytes`.
pub(crate) fn start_raw_logged_daemon_rotating(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
) -> RawRun {
    start_raw_logged_daemon_with(dir, raw_segment_bytes, None)
}

/// As [`start_raw_logged_daemon_rotating`], with a board that streams `status_frames` STATUS frames and then goes quiet.
pub(crate) fn start_raw_logged_daemon_with(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
    status_frames: Option<usize>,
) -> RawRun {
    start_raw_logged_daemon_marked(dir, raw_segment_bytes, status_frames, None)
}

/// As [`start_raw_logged_daemon_with`], with the board's progress kept in the returned mark, for a test that waits until
/// the daemon has drained the board's finite stream (#1688).
pub(crate) fn start_raw_logged_daemon_finite(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
    status_frames: Option<usize>,
) -> (RawRun, BoardMark) {
    let mark = BoardMark::default();
    let run =
        start_raw_logged_daemon_marked(dir, raw_segment_bytes, status_frames, Some(mark.clone()));
    (run, mark)
}

pub(crate) fn start_raw_logged_daemon_marked(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
    status_frames: Option<usize>,
    mark: Option<BoardMark>,
) -> RawRun {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let (master_fd, slave_path) = open_pty();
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
    let board = spawn_recording_board(
        master_fd,
        q0,
        want_crc,
        Arc::clone(&board_stop),
        status_frames,
        mark,
    );
    let daemon_shutdown = Arc::new(AtomicBool::new(false));
    let d_sh = Arc::clone(&daemon_shutdown);
    let sock_path = dir.join("daemon.sock");
    let raw_base = dir.join("link.jsonl.raw");
    let daemon = thread::spawn(move || {
        run_daemon(
            DaemonOptions {
                sock_path,
                serial: serial_cfg,
                ik,
                lash: None,
                rate_hz: 400.0,
                clock: None,
                raw_base: Some(raw_base),
                raw_segment_bytes,
                hub: HubClass::Default,
                limits: None,
            },
            d_sh,
        )
    });
    (board, board_stop, daemon, daemon_shutdown)
}

/// The raw link log of a test daemon, in its own directory: the configuration REAL runs in.
pub(crate) fn raw_base_in() -> Option<std::path::PathBuf> {
    Some(raw_test_dir().join("link.jsonl.raw"))
}

/// A fresh directory for one test's daemon socket and raw log. The name carries no test name on purpose: a
/// unix socket path is capped (104 bytes including the NUL on macOS), and jobdesk's TMPDIR on a loaded node
/// is already 66 chars, so `sp2-e2e-raw-live-anchor-<pid>/daemon.sock` (108) made the daemon's bind fail in
/// its thread while the test waited out its connect budget for a socket that would never appear (#1681).
/// The pid separates concurrent test binaries on one node, the counter tests within this one.
pub(crate) static RAW_DIR_SEQ: AtomicUsize = AtomicUsize::new(0);

pub(crate) fn raw_test_dir() -> std::path::PathBuf {
    let seq = RAW_DIR_SEQ.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("s2e-{}-{seq}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}
