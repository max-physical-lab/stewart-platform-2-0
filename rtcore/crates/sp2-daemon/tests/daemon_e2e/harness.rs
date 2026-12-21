//! End-to-end integration test for the 3-thread `sp2-daemon` over a real
//! POSIX pty (simulating a G474 board at 800 Hz) and a real Unix domain socket.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::TAU;
use std::ffi::CStr;
use std::fs;
use std::io::{Read, Write};
use std::os::fd::RawFd;
use std::os::unix::net::UnixStream;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, mpsc};
use std::thread;
use std::time::{Duration, Instant};

use sp2_core::LEGS;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::wire::*;
use sp2_daemon::link_clock::monotonic_s;
use sp2_daemon::protocol::*;
use sp2_daemon::rawlog::SEGMENT_BYTES;
use sp2_daemon::serial_io::SerialConfig;
use sp2_daemon::{DaemonOptions, run_daemon};

/// One daemon at a time: each starts four threads, and run in parallel these tests failed with EAGAIN from a thread spawn (job 27663:
/// `run_daemon` returned it before the socket was bound, so every connect in the window was refused). Run alone, they pass (job 27662).
pub(super) static DAEMON_TURN: Mutex<()> = Mutex::new(());

/// How long one test may hold its turn before the binary gives up on it (#1394). The slowest test takes 13.5 s alone (job 34288, the rest
/// under 5 s); a whole run once sat 2 h 20 min at 0 % CPU (job 28887) because nothing bounded it. 120 s leaves the loaded-Mac waits of
/// `max-physical-lab/stewart-platform-2-0#1369` room and still ends a wedge in minutes.
pub(super) const TURN_BUDGET: Duration = Duration::from_secs(120);

/// The sp2-daemon child processes a test spawned (`BoardDaemon`), so the watchdog can end them before it aborts: `abort` runs no `Drop`.
pub(super) static CHILDREN: Mutex<Vec<libc::pid_t>> = Mutex::new(Vec::new());

/// Read one whole IPC frame from the daemon, blocking: the test client's side of `FrameReader` (the daemon's non-blocking
/// reader), looped until a frame completes. `FrameReader` never reads past the frame, so a fresh one per call loses nothing.
pub(super) fn read_ipc_frame(r: &mut impl Read) -> std::io::Result<(u8, Vec<u8>)> {
    let mut reader = FrameReader::new();
    loop {
        if let Some(frame) = reader.try_read(r)? {
            return Ok(frame);
        }
    }
}

/// A test's turn: the lock, and the watchdog that ends the binary when the test overstays `TURN_BUDGET`. Dropping it ends both.
pub(super) struct Turn {
    _lock: MutexGuard<'static, ()>,
    _done: mpsc::Sender<()>,
}

/// Take the turn and arm the watchdog. Past `TURN_BUDGET` it names the test (libtest names each test's thread after it), kills the
/// daemon children still registered, and aborts, so a wedged run fails loudly instead of holding the machine.
pub(super) fn daemon_turn() -> Turn {
    let lock = DAEMON_TURN
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let test = thread::current()
        .name()
        .unwrap_or("<a test on an unnamed thread>")
        .to_string();
    let (done, ended) = mpsc::channel::<()>();
    thread::spawn(move || {
        if ended.recv_timeout(TURN_BUDGET) == Err(mpsc::RecvTimeoutError::Timeout) {
            let children = CHILDREN
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            // Straight to fd 2: libtest captures `eprintln!` from this thread too (it inherits the test's capture) and prints a test's
            // capture only when the test ends, which `abort` prevents (job 34305: the message never appeared).
            let _ = writeln!(
                std::io::stderr(),
                "daemon_e2e: {test} still running after {} s: killing its sp2-daemon children {children:?} and aborting (#1394)",
                TURN_BUDGET.as_secs()
            );
            for &pid in children.iter() {
                // SAFETY: a child this binary spawned and has not reaped (`finish` reaps and unregisters it), so the pid is still ours,
                // as a live process or a zombie: never reused by another process.
                unsafe { libc::kill(pid, libc::SIGKILL) };
            }
            std::process::abort();
        }
    });
    Turn {
        _lock: lock,
        _done: done,
    }
}

pub(super) fn symmetric_ik() -> CrankIK {
    let (center, legs) = symmetric_legs();
    CrankIK::new(center, legs)
}

/// The rig's platform centre and leg geometry, shared by the in-process
/// harness and the rig file the binary reads.
pub(super) fn symmetric_legs() -> ([f64; 3], [LegGeom; LEGS]) {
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
        let w = [base_ang.cos(), base_ang.sin(), 0.0];
        let e1 = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
        let e2 = [0.0, 0.0, 1.0];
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
            e2,
            w,
            c: crank,
            rod,
        };
    }
    (center, legs)
}

/// `rig.json` for the binary: each leg's joint axis, crank and upper point, in
/// the schema `rig.rs` reads (identity mount, so the points are base-frame).
pub(super) fn symmetric_rig_json() -> String {
    let (center, legs) = symmetric_legs();
    let legs: Vec<serde_json::Value> = legs
        .iter()
        .map(|g| {
            let lower = [
                g.pivot[0] + g.c * g.e1[0],
                g.pivot[1] + g.c * g.e1[1],
                g.pivot[2] + g.c * g.e1[2],
            ];
            serde_json::json!({
                "joints": [{ "point": g.pivot, "dir": g.w }],
                "lower": lower,
                "upper": g.upper,
                "mount": { "R": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], "t": [0.0, 0.0, 0.0] },
            })
        })
        .collect();
    serde_json::json!({ "platform": { "center": center }, "legs": legs }).to_string()
}

/// What the status board saw of the daemon's end, in order (#1393).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Saw {
    /// a POWER stop (the brake-and-hold the daemon writes on a loss or a shutdown)
    Stop,
    /// the port let go: the pty's slave closed by its last holder, the daemon
    Released,
}

/// A G474 stand-in for the binary's pty: streams STATUS in `state` (its drives on iff On), answers POWER, and counts the TARGETs it
/// reads (`targets`). Its clock is its own wall, or the link time of `clock` when the daemon is given one (an emulator's board). While
/// `quiet` is Some, it sends HEALTH every 10th STATUS with that host-quiet flag (1: the board holds after a host silence, so the daemon
/// writes no TARGET until it is 0).
#[allow(clippy::too_many_arguments)]
pub(super) fn spawn_status_board(
    master_fd: RawFd,
    q: [f64; LEGS],
    want_crc: u32,
    stop: Arc<AtomicBool>,
    state: Arc<Mutex<BoardState>>,
    targets: Arc<AtomicUsize>,
    clock: Option<ClockFile>,
    quiet: Arc<Mutex<Option<u8>>>,
    saw: Arc<Mutex<Vec<Saw>>>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut ack: u16 = 0;
        let mut buf = [0u8; 2048];
        let mut linked = false; // (a read before the daemon opened the slave is no release)
        while !stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            let hung_up = n == 0
                || (n < 0 && std::io::Error::last_os_error().raw_os_error() == Some(libc::EIO));
            if linked && hung_up {
                let mut saw = saw.lock().unwrap();
                if saw.last() != Some(&Saw::Released) {
                    saw.push(Saw::Released);
                }
            }
            if n > 0 {
                linked = true;
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        unsafe {
                            libc::write(master_fd, a.as_ptr().cast(), a.len());
                        }
                    }
                    if let WireMsg::Target(_) = msg {
                        targets.fetch_add(1, Ordering::Relaxed);
                    }
                    if let WireMsg::Power(p) = msg {
                        if p.action == PowerAction::Stop {
                            saw.lock().unwrap().push(Saw::Stop);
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
            seq = seq.wrapping_add(1);
            let stamp = clock
                .as_ref()
                .map_or_else(|| origin.elapsed().as_secs_f64(), ClockFile::now);
            let now_state = *state.lock().unwrap();
            let drive = if now_state == BoardState::On {
                DriveState::On
            } else {
                DriveState::Off
            };
            let st = encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [stamp; LEGS],
                    q,
                    state: now_state,
                    drives: [drive; LEGS],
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
            if let Some(q) = *quiet.lock().unwrap()
                && seq.is_multiple_of(10)
            {
                let h = encode(&WireMsg::Health(Box::new(quiet_health(seq, q)))).unwrap();
                unsafe {
                    libc::write(master_fd, h.as_ptr().cast(), h.len());
                }
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
    })
}

/// Reads IPC events until one matches or `within` passes.
pub(super) fn await_event(
    stream: &mut UnixStream,
    want: impl Fn(&IpcEvent) -> bool,
    within: Duration,
) -> Option<IpcEvent> {
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_JSON_EVENT
        {
            let ev: IpcEvent = serde_json::from_slice(&payload).unwrap();
            if want(&ev) {
                return Some(ev);
            }
        }
    }
    None
}

/// Reads telemetry until the link is up (flags bit0), or `within` passes.
pub(super) fn await_link_up(stream: &mut UnixStream, within: Duration) -> bool {
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_BIN_TELEMETRY
        {
            let snap = TelemetrySnapshot::from_bytes(&payload).unwrap();
            if snap.flags & 1 != 0 {
                return true;
            }
        }
    }
    false
}

/// Every IPC event read over `within`.
pub(super) fn events_for(stream: &mut UnixStream, within: Duration) -> Vec<IpcEvent> {
    let mut got = Vec::new();
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_JSON_EVENT
        {
            got.push(serde_json::from_slice(&payload).unwrap());
        }
    }
    got
}

/// The silences (`ThreadStall`, ms) of `thread` of `min_ms` or more among `events`.
pub(super) fn stalls_of(events: &[IpcEvent], thread: &str, min_ms: f64) -> Vec<f64> {
    events
        .iter()
        .filter_map(|ev| match ev {
            IpcEvent::ThreadStall { thread: t, ms, .. } if t == thread && *ms >= min_ms => {
                Some(*ms)
            }
            _ => None,
        })
        .collect()
}

/// A HEALTH frame whose only news is the host-quiet flag `quiet_now` (its hold begun at 1; the fields before it zero, the motor supply on).
pub(super) fn quiet_health(seq: u16, quiet_now: u8) -> HealthMsg {
    HealthMsg {
        seq,
        f5_deferred: 0,
        f5_clipped: 0,
        stray: 0,
        bad_crc: 0,
        tx_refused: 0,
        tec: [0; 2],
        rec: [0; 2],
        asks: [0; LEGS],
        misses: [0; LEGS],
        skips: [0; LEGS],
        slips: [0; LEGS],
        giveups: [0; LEGS],
        // (the tail is cumulative: the quiet field is on the wire only after every one before it)
        reset: Some(0),
        up_ms: Some(0),
        turns: Some([0; LEGS]),
        turns_crc: Some(0),
        aux: Some([0; 7]),
        fan: Some(FanState {
            seq: 0,
            level: 0,
            pm: 0,
            duty: 0,
            kick: false,
        }),
        mpwr: Some(MpwrState {
            seq: 0,
            on: true,
            ms: 0,
            dwell_ms: 0,
        }),
        ambiguous: Some([None; LEGS]),
        down: Some([0; 4]),
        quiet: Some((1, quiet_now, 0)),
        tgt: None,
    }
}

pub(super) fn open_pty() -> (RawFd, String) {
    let mut master: libc::c_int = -1;
    let mut slave: libc::c_int = -1;
    let mut name_buf = [0 as libc::c_char; 256];
    // SAFETY: POSIX openpty with valid output buffers.
    let rc = unsafe {
        libc::openpty(
            &mut master,
            &mut slave,
            name_buf.as_mut_ptr(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    assert_eq!(rc, 0, "openpty failed");
    // Close our slave handle; sp2-daemon will open the slave path directly.
    unsafe {
        libc::close(slave);
        let flags = libc::fcntl(master, libc::F_GETFL);
        libc::fcntl(master, libc::F_SETFL, flags | libc::O_NONBLOCK);
        let mut tio: libc::termios = std::mem::zeroed();
        if libc::tcgetattr(master, &mut tio) == 0 {
            libc::cfmakeraw(&mut tio);
            libc::tcsetattr(master, libc::TCSANOW, &tio);
        }
    }
    let name = unsafe { CStr::from_ptr(name_buf.as_ptr()) }
        .to_str()
        .unwrap()
        .to_string();
    (master, name)
}

/// Writes what the pty accepts now, and keeps exactly those bytes.
/// A fake board's answer to the daemon's connect probe (MPWR_QUERY, max-physical-lab/stewart-platform-2-0#1484): the supply is on.
pub(super) fn probe_answer(msg: &WireMsg) -> Option<Vec<u8>> {
    match msg {
        WireMsg::Mpwr(m) => Some(
            encode(&WireMsg::MpwrState(MpwrState {
                seq: m.seq,
                on: true,
                ms: 0,
                dwell_ms: 0,
            }))
            .unwrap(),
        ),
        _ => None,
    }
}

/// How long a test waits for a daemon's socket to listen. The daemon spawns its threads before it binds
/// (`run_daemon` in lib.rs), so on a loaded runner the bind can take seconds of wall time while the test
/// thread is simply not scheduled: a fixed try count judged that scheduling luck, not the daemon (#1681:
/// three tests panicked here under full-suite load while passing alone). The wait judges on the connect
/// succeeding; this is only the bound that ends a daemon that never listens. Half the turn budget, so a
/// wedged start still fails inside the turn the watchdog names.
pub(super) const CONNECT_BUDGET: Duration = Duration::from_secs(60);

/// Connects to the daemon's socket once it listens, or gives up after `within`.
pub(super) fn try_connect_until(
    sock_path: &std::path::Path,
    within: Duration,
) -> Option<UnixStream> {
    let deadline = Instant::now() + within;
    loop {
        if let Ok(s) = UnixStream::connect(sock_path) {
            return Some(s);
        }
        if Instant::now() >= deadline {
            return None;
        }
        thread::sleep(Duration::from_millis(20));
    }
}

/// Connects to the daemon's socket once it listens.
pub(super) fn connect_when_listening(sock_path: &std::path::Path) -> UnixStream {
    let stream = try_connect_until(sock_path, CONNECT_BUDGET);
    assert!(
        stream.is_some(),
        "connect to sp2-daemon unix socket at {sock_path:?}"
    );
    stream.unwrap()
}

/// Reads IPC events as JSON until one matches or `within` passes.
pub(super) fn await_json_event(
    stream: &mut UnixStream,
    want: impl Fn(&serde_json::Value) -> bool,
    within: Duration,
) -> Option<serde_json::Value> {
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_JSON_EVENT
        {
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            if want(&ev) {
                return Some(ev);
            }
        }
    }
    None
}

/// The board's thread (its written and read bytes), the board's stop flag, the daemon's thread and its shutdown flag.
pub(super) type RawRun = (
    thread::JoinHandle<(Vec<u8>, Vec<u8>)>,
    Arc<AtomicBool>,
    thread::JoinHandle<std::io::Result<()>>,
    Arc<AtomicBool>,
);

/// A daemon over a fresh pty with a recording board, its raw log under `dir`.
pub(super) fn start_raw_logged_daemon(dir: &std::path::Path) -> RawRun {
    start_raw_logged_daemon_with(dir, SEGMENT_BYTES, None)
}

/// As [`start_raw_logged_daemon`], with the raw log's segments rotating at `raw_segment_bytes`.
pub(super) fn start_raw_logged_daemon_rotating(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
) -> RawRun {
    start_raw_logged_daemon_with(dir, raw_segment_bytes, None)
}

/// As [`start_raw_logged_daemon_rotating`], with a board that streams `status_frames` STATUS frames and then goes quiet.
pub(super) fn start_raw_logged_daemon_with(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
    status_frames: Option<usize>,
) -> RawRun {
    start_raw_logged_daemon_marked(dir, raw_segment_bytes, status_frames, None)
}

/// As [`start_raw_logged_daemon_with`], with the board's progress kept in the returned mark, for a test that waits until
/// the daemon has drained the board's finite stream (#1688).
pub(super) fn start_raw_logged_daemon_finite(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
    status_frames: Option<usize>,
) -> (RawRun, BoardMark) {
    let mark = BoardMark::default();
    let run =
        start_raw_logged_daemon_marked(dir, raw_segment_bytes, status_frames, Some(mark.clone()));
    (run, mark)
}

pub(super) fn start_raw_logged_daemon_marked(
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
        turns: [0; LEGS],
        current: [CURRENT_DEFAULT; LEGS],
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
                rise: 200e-6,
                rebase: 1.0,
                clock: None,
                raw_base: Some(raw_base),
                raw_segment_bytes,
            },
            d_sh,
        )
    });
    (board, board_stop, daemon, daemon_shutdown)
}

/// The raw link log of a test daemon, in its own directory: the configuration REAL runs in.
pub(super) fn raw_base_in() -> Option<std::path::PathBuf> {
    Some(raw_test_dir().join("link.jsonl.raw"))
}

/// A fresh directory for one test's daemon socket and raw log. The name carries no test name on purpose: a
/// unix socket path is capped (104 bytes including the NUL on macOS), and jobdesk's TMPDIR on a loaded node
/// is already 66 chars, so `sp2-e2e-raw-live-anchor-<pid>/daemon.sock` (108) made the daemon's bind fail in
/// its thread while the test waited out its connect budget for a socket that would never appear (#1681).
/// The pid separates concurrent test binaries on one node, the counter tests within this one.
pub(super) static RAW_DIR_SEQ: AtomicUsize = AtomicUsize::new(0);

pub(super) fn raw_test_dir() -> std::path::PathBuf {
    let seq = RAW_DIR_SEQ.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("s2e-{}-{seq}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

/// The host's link clock file as an emulator's host writes it (host/base/clock.py: segment [version, link0, wall0, scale], progress,
/// capacity; 12 native float64s, written under the file's flock), and its link time as the board reads it.
#[derive(Clone)]
pub(super) struct ClockFile {
    pub(super) path: std::path::PathBuf,
    segment: Arc<Mutex<[f64; 3]>>,
}

impl ClockFile {
    /// A file whose link time is `link0` now and runs at `scale`.
    pub(super) fn new(path: std::path::PathBuf, link0: f64, scale: f64) -> Self {
        let file = Self {
            path,
            segment: Arc::new(Mutex::new([link0, monotonic_s(), scale])),
        };
        file.write([link0, monotonic_s(), scale]);
        file
    }

    pub(super) fn now(&self) -> f64 {
        let [link0, wall0, scale] = *self.segment.lock().unwrap();
        link0 + (monotonic_s() - wall0) * scale
    }

    /// Link time goes on at `scale` from where it is (0: held), as host/base/clock.py `set_scale` writes it.
    pub(super) fn set_scale(&self, scale: f64) {
        let mut segment = self.segment.lock().unwrap();
        let wall = monotonic_s();
        let link = segment[0] + (wall - segment[1]) * segment[2];
        *segment = [link, wall, scale];
        self.write(*segment);
    }

    pub(super) fn write(&self, [link0, wall0, scale]: [f64; 3]) {
        use std::os::fd::AsRawFd;
        use std::os::unix::fs::FileExt;
        let mut values = [0.0_f64; 12];
        values[..4].copy_from_slice(&[1.0, link0, wall0, scale]);
        let bytes: Vec<u8> = values.iter().flat_map(|v| v.to_ne_bytes()).collect();
        let file = fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(&self.path)
            .unwrap();
        // SAFETY: flock on a descriptor this function owns; the daemon reads the file under the same lock.
        unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX) };
        file.write_all_at(&bytes, 0).unwrap();
        unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_UN) };
    }
}

/// What a finite recording board has done so far, for a test that waits until the daemon has drained the board's whole
/// stream (#1688): the bytes written to the pty, and whether the stream is over.
#[derive(Clone, Default)]
pub(super) struct BoardMark {
    pub(super) written: Arc<AtomicUsize>,
    pub(super) finished: Arc<AtomicBool>,
}

/// The fake board of the raw-log tests: answers POWER, streams STATUS, and keeps the bytes it wrote and the bytes it read.
/// `status_frames`: it streams that many STATUS frames and then only answers (a finite stream a test can wait out and compare
/// whole); `None`: it streams until stopped. `mark`: the board's progress, when a test waits on it.
pub(super) fn spawn_recording_board(
    master_fd: RawFd,
    q: [f64; LEGS],
    want_crc: u32,
    stop: Arc<AtomicBool>,
    status_frames: Option<usize>,
    mark: Option<BoardMark>,
) -> thread::JoinHandle<(Vec<u8>, Vec<u8>)> {
    thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut ack: u16 = 0;
        let mut buf = [0u8; 2048];
        let mut written = Vec::new();
        let mut received = Vec::new();
        let mut frames = 0usize;
        while !stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n > 0 {
                received.extend_from_slice(&buf[..n as usize]);
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        write_board(master_fd, &a, &mut written, mark.as_ref());
                    }
                    // A finite board is silent once its stream is over: the daemon's Stop at shutdown is not answered, so what the
                    // board wrote is exactly the stream a test compares with the log.
                    if let WireMsg::Power(p) = msg
                        && status_frames.is_none_or(|n| frames < n)
                    {
                        ack = p.seq;
                        let rep = encode(&WireMsg::Reply(Reply {
                            seq: p.seq,
                            ok: true,
                            text: String::new(),
                        }))
                        .unwrap();
                        write_board(master_fd, &rep, &mut written, mark.as_ref());
                    }
                }
            }
            if status_frames.is_some_and(|n| frames >= n) {
                thread::sleep(Duration::from_millis(2));
                continue;
            }
            frames += 1;
            seq = seq.wrapping_add(1);
            let stamp = origin.elapsed().as_secs_f64();
            let st = encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [stamp; LEGS],
                    q,
                    state: BoardState::Off,
                    drives: [DriveState::Off; LEGS],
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
            write_board(master_fd, &st, &mut written, mark.as_ref());
            // The stream is over: every byte the board will write from its stream is in the pty.
            if status_frames == Some(frames)
                && let Some(m) = &mark
            {
                m.finished.store(true, Ordering::Relaxed);
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
        (written, received)
    })
}

/// Writes what the pty accepts now, and keeps exactly those bytes.
pub(super) fn write_board(
    master_fd: RawFd,
    bytes: &[u8],
    written: &mut Vec<u8>,
    mark: Option<&BoardMark>,
) {
    let n = unsafe { libc::write(master_fd, bytes.as_ptr().cast(), bytes.len()) };
    if n > 0 {
        written.extend_from_slice(&bytes[..n as usize]);
        if let Some(m) = mark {
            m.written.store(written.len(), Ordering::Relaxed);
        }
    }
}
