//! End-to-end integration test for the 3-thread `sp2-daemon` over a real
//! POSIX pty (simulating a G474 board at 800 Hz) and a real Unix domain socket.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::TAU;
use std::ffi::CStr;
use std::fs;
use std::io::{Read, Write};
use std::os::fd::RawFd;
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, mpsc};
use std::thread;
use std::time::{Duration, Instant};

use sp2_core::LEGS;
use sp2_core::engine::MachineState;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::wire::*;
use sp2_daemon::link_clock::monotonic_s;
use sp2_daemon::protocol::*;
use sp2_daemon::rawlog::{DOWN, HEADER_LEN, SEGMENT_BYTES, UP};
use sp2_daemon::serial_io::SerialConfig;
use sp2_daemon::{DaemonOptions, run_daemon};

/// One daemon at a time: each starts four threads, and run in parallel these tests failed with EAGAIN from a thread spawn (job 27663:
/// `run_daemon` returned it before the socket was bound, so every connect in the window was refused). Run alone, they pass (job 27662).
static DAEMON_TURN: Mutex<()> = Mutex::new(());

/// How long one test may hold its turn before the binary gives up on it (#1394). The slowest test takes 13.5 s alone (job 34288, the rest
/// under 5 s); a whole run once sat 2 h 20 min at 0 % CPU (job 28887) because nothing bounded it. 120 s leaves the loaded-Mac waits of
/// `max-physical-lab/stewart-platform-2-0#1369` room and still ends a wedge in minutes.
const TURN_BUDGET: Duration = Duration::from_secs(120);

/// The sp2-daemon child processes a test spawned (`BoardDaemon`), so the watchdog can end them before it aborts: `abort` runs no `Drop`.
static CHILDREN: Mutex<Vec<libc::pid_t>> = Mutex::new(Vec::new());

/// Read one whole IPC frame from the daemon, blocking: the test client's side of `FrameReader` (the daemon's non-blocking
/// reader), looped until a frame completes. `FrameReader` never reads past the frame, so a fresh one per call loses nothing.
fn read_ipc_frame(r: &mut impl Read) -> std::io::Result<(u8, Vec<u8>)> {
    let mut reader = FrameReader::new();
    loop {
        if let Some(frame) = reader.try_read(r)? {
            return Ok(frame);
        }
    }
}

/// A test's turn: the lock, and the watchdog that ends the binary when the test overstays `TURN_BUDGET`. Dropping it ends both.
struct Turn {
    _lock: MutexGuard<'static, ()>,
    _done: mpsc::Sender<()>,
}

/// Take the turn and arm the watchdog. Past `TURN_BUDGET` it names the test (libtest names each test's thread after it), kills the
/// daemon children still registered, and aborts, so a wedged run fails loudly instead of holding the machine.
fn daemon_turn() -> Turn {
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

fn symmetric_ik() -> CrankIK {
    let (center, legs) = symmetric_legs();
    CrankIK::new(center, legs)
}

/// The rig's platform centre and leg geometry, shared by the in-process
/// harness and the rig file the binary reads.
fn symmetric_legs() -> ([f64; 3], [LegGeom; LEGS]) {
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
fn symmetric_rig_json() -> String {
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
enum Saw {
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
fn spawn_status_board(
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
fn await_event(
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
fn await_link_up(stream: &mut UnixStream, within: Duration) -> bool {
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
fn events_for(stream: &mut UnixStream, within: Duration) -> Vec<IpcEvent> {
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
fn stalls_of(events: &[IpcEvent], thread: &str, min_ms: f64) -> Vec<f64> {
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
fn quiet_health(seq: u16, quiet_now: u8) -> HealthMsg {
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

/// The host's link clock file as an emulator's host writes it (host/base/clock.py: segment [version, link0, wall0, scale], progress,
/// capacity; 12 native float64s, written under the file's flock), and its link time as the board reads it.
#[derive(Clone)]
struct ClockFile {
    path: std::path::PathBuf,
    segment: Arc<Mutex<[f64; 3]>>,
}

impl ClockFile {
    /// A file whose link time is `link0` now and runs at `scale`.
    fn new(path: std::path::PathBuf, link0: f64, scale: f64) -> Self {
        let file = Self {
            path,
            segment: Arc::new(Mutex::new([link0, monotonic_s(), scale])),
        };
        file.write([link0, monotonic_s(), scale]);
        file
    }

    fn now(&self) -> f64 {
        let [link0, wall0, scale] = *self.segment.lock().unwrap();
        link0 + (monotonic_s() - wall0) * scale
    }

    /// Link time goes on at `scale` from where it is (0: held), as host/base/clock.py `set_scale` writes it.
    fn set_scale(&self, scale: f64) {
        let mut segment = self.segment.lock().unwrap();
        let wall = monotonic_s();
        let link = segment[0] + (wall - segment[1]) * segment[2];
        *segment = [link, wall, scale];
        self.write(*segment);
    }

    fn write(&self, [link0, wall0, scale]: [f64; 3]) {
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

/// A child sp2-daemon on a status board, its client connected and the link up, the board put in `state` (it comes up Off: a board On at
/// connect is owed a stop, and no TARGET is written while a stop is owed) and 300 ms of events read after. With `link`, the daemon and
/// the board run on a link clock file starting at that link time and scale (an emulator's).
struct BoardDaemon {
    /// the daemon, or the shell that started it (`start_under_a_shell`)
    child: std::process::Child,
    /// the shell's process group, which the daemon is in; None: `child` is the daemon
    shell_group: Option<libc::pid_t>,
    /// the read end of the daemon's stderr while the test keeps it (`How::StderrKept`, `How::UnderAShell`)
    err: Option<std::process::ChildStderr>,
    stream: UnixStream,
    targets: Arc<AtomicUsize>,
    board_stop: Arc<AtomicBool>,
    board: Option<thread::JoinHandle<()>>,
    saw: Arc<Mutex<Vec<Saw>>>,
    clock: Option<ClockFile>,
    /// The board's host-quiet flag in its HEALTH frames (None: no HEALTH).
    quiet: Arc<Mutex<Option<u8>>>,
    dir: std::path::PathBuf,
}

/// How a test's daemon is started.
#[derive(Clone, Copy, PartialEq, Eq)]
enum How {
    /// the test's child, its stderr to /dev/null
    Alone,
    /// the test's child, its stderr a pipe the test keeps
    StderrKept,
    /// a shell's background child, the shell the test's child; the daemon's stderr the shell's, a pipe the test keeps
    UnderAShell,
}

impl BoardDaemon {
    fn start(name: &str, state: BoardState, link: Option<(f64, f64)>) -> Self {
        Self::start_owned(name, state, link, How::Alone)
    }

    /// The daemon started by a shell the test can kill, as a host that dies leaves it (#1393): the shell runs it in the background in
    /// a process group of its own, says its pid and waits.
    fn start_under_a_shell(name: &str, state: BoardState) -> (Self, libc::pid_t) {
        let mut d = Self::start_owned(name, state, None, How::UnderAShell);
        let mut out = d.child.stdout.take().unwrap();
        let mut line = Vec::new();
        let mut byte = [0u8; 1];
        while out.read(&mut byte).unwrap() == 1 && byte[0] != b'\n' {
            line.push(byte[0]);
        }
        let daemon = String::from_utf8(line).unwrap().trim().parse().unwrap();
        (d, daemon)
    }

    /// The daemon with its stderr a pipe the test reads, so the test can take it away (`lose_stderr`) as a dead hub does (#1393, #1523).
    fn start_with_stderr(name: &str, state: BoardState) -> Self {
        Self::start_owned(name, state, None, How::StderrKept)
    }

    /// The hub's death as the daemon sees it on stderr: the pipe's read end gone, so its next line is EPIPE (Rust ignores SIGPIPE).
    fn lose_stderr(&mut self) {
        drop(
            self.err
                .take()
                .expect("a daemon started with its stderr kept"),
        );
    }

    fn start_owned(name: &str, state: BoardState, link: Option<(f64, f64)>, how: How) -> Self {
        let q0 = symmetric_ik().solve(&ZERO_POSE, None, None).unwrap();
        let want_crc = SerialConfig {
            device: String::new(),
            expected_fw: None,
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1; LEGS],
            turns: [0; LEGS],
            current: [CURRENT_DEFAULT; LEGS],
            q_ref: None,
            adoptable: Vec::new(),
            link_timeout_s: 1.0,
        }
        .expected_crc();
        let (master_fd, slave_path) = open_pty();
        let dir = std::env::temp_dir().join(format!("sp2-pause-{name}-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let rig = dir.join("rig.json");
        fs::write(&rig, symmetric_rig_json()).unwrap();
        let sock_path = dir.join("sock");
        let _ = fs::remove_file(&sock_path);
        let clock = link.map(|(link0, scale)| ClockFile::new(dir.join("clock"), link0, scale));

        let board_stop = Arc::new(AtomicBool::new(false));
        let board_state = Arc::new(Mutex::new(BoardState::Off));
        let targets = Arc::new(AtomicUsize::new(0));
        let quiet = Arc::new(Mutex::new(None));
        let saw = Arc::new(Mutex::new(Vec::new()));
        let board = spawn_status_board(
            master_fd,
            q0,
            want_crc,
            Arc::clone(&board_stop),
            Arc::clone(&board_state),
            Arc::clone(&targets),
            clock.clone(),
            Arc::clone(&quiet),
            Arc::clone(&saw),
        );
        let mut args = vec![
            "--sock".to_string(),
            sock_path.to_str().unwrap().to_string(),
            "--serial".to_string(),
            slave_path,
            "--rig".to_string(),
            rig.to_str().unwrap().to_string(),
            "--link-timeout".to_string(),
            "1".to_string(),
        ];
        if let Some(clock) = &clock {
            args.extend([
                "--clock".to_string(),
                clock.path.to_str().unwrap().to_string(),
            ]);
        }
        // stdout to /dev/null, and stderr too unless the test keeps it: a daemon holding the run's output held a job's pipe open for hours
        // (#1393). A kept stderr is a pipe the test reads (the hub's, host/rtclient/conn.py); the daemon writes too little to fill it.
        let err = if how == How::Alone {
            Stdio::null()
        } else {
            Stdio::piped()
        };
        let mut child = if how == How::UnderAShell {
            Command::new("sh")
                .arg("-c")
                .arg(r#""$0" "$@" >/dev/null & echo $!; exec sleep 600"#)
                .arg(env!("CARGO_BIN_EXE_sp2-daemon"))
                .args(&args)
                .process_group(0)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(err)
                .spawn()
                .expect("spawn sh for sp2-daemon")
        } else {
            Command::new(env!("CARGO_BIN_EXE_sp2-daemon"))
                .args(&args)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(err)
                .spawn()
                .expect("spawn sp2-daemon")
        };
        let err = child.stderr.take();
        let pid = libc::pid_t::try_from(child.id()).unwrap();
        let shell_group = (how == How::UnderAShell).then_some(pid);
        CHILDREN
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .push(pid);

        let mut stream = connect_when_listening(&sock_path);
        stream
            .set_read_timeout(Some(Duration::from_millis(200)))
            .unwrap();
        // LinkState up is a one-shot event that can precede this client's connect;
        // the telemetry flag (bit0: link_up) is streamed, so it is race-free.
        assert!(
            await_link_up(&mut stream, Duration::from_secs(5)),
            "the link never came up"
        );
        *board_state.lock().unwrap() = state;
        let _ = events_for(&mut stream, Duration::from_millis(300));
        Self {
            child,
            shell_group,
            err,
            stream,
            targets,
            board_stop,
            board: Some(board),
            saw,
            clock,
            quiet,
            dir,
        }
    }

    fn targets(&self) -> usize {
        self.targets.load(Ordering::Relaxed)
    }

    /// The daemon paused as a whole process for `ms` wall ms, and continued.
    fn pause(&self, ms: u64) {
        let pid = libc::pid_t::try_from(self.child.id()).unwrap();
        // SAFETY: the pid is our own child, stopped and continued in turn.
        unsafe { libc::kill(pid, libc::SIGSTOP) };
        thread::sleep(Duration::from_millis(ms));
        unsafe { libc::kill(pid, libc::SIGCONT) };
    }

    fn finish(self) {
        drop(self);
    }
}

/// Whatever the test did or where it panicked, its daemon ends with it (#1393: `Child` does not kill on drop, and a failed assertion
/// before `finish` left the daemon running with the test's output). The shell's group goes first, while the shell is still unreaped, so
/// its pid, the group's id, cannot have been reused.
impl Drop for BoardDaemon {
    fn drop(&mut self) {
        if let Some(group) = self.shell_group {
            // SAFETY: the group of a shell this test spawned and has not reaped.
            unsafe { libc::killpg(group, libc::SIGKILL) };
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        let pid = libc::pid_t::try_from(self.child.id()).unwrap();
        CHILDREN
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .retain(|&p| p != pid);
        self.board_stop.store(true, Ordering::Release);
        if let Some(board) = self.board.take() {
            let _ = board.join();
        }
        let _ = fs::remove_dir_all(&self.dir);
    }
}

/// A child sp2-daemon on a status board put in `state`, paused as a whole process (SIGSTOP for 300 ms) and continued. Returns the TARGETs
/// the board read before the pause and every event in the 2 s after it.
fn paused_daemon(name: &str, state: BoardState) -> (usize, Vec<IpcEvent>) {
    let _turn = daemon_turn();
    let mut d = BoardDaemon::start(name, state, None);
    let before = d.targets();
    d.pause(300);
    let events = events_for(&mut d.stream, Duration::from_secs(2));
    d.finish();
    (before, events)
}

/// #1393: a daemon whose owner dies ends as on SIGTERM: the brake-and-hold stop written, then the port let go, so the owner's successor
/// (the hub launchd restarts after host_died, exit 75) can take the port (flock + TIOCEXCL), and a test's output is not held open. The
/// owner here is a shell, killed and left unreaped, as a host that dies leaves its daemon; its stderr, the hub's pipe, goes first, so the
/// daemon says why it ends into a dead pipe (a bare `eprintln!` there panicked the sig-watch thread and the port was kept).
#[test]
fn a_daemon_whose_owner_dies_writes_its_stop_then_lets_the_port_go() {
    let _turn = daemon_turn();
    let (mut d, daemon) = BoardDaemon::start_under_a_shell("owner", BoardState::Off);
    d.saw.lock().unwrap().clear();
    d.lose_stderr();
    d.child.kill().unwrap(); // the owner dies (reaped only by Drop: the daemon is reparented at once)
    let deadline = Instant::now() + Duration::from_secs(5);
    while !d.saw.lock().unwrap().contains(&Saw::Released) {
        assert!(
            Instant::now() < deadline,
            "the daemon (pid {daemon}) still holds the port 5 s after its owner died; the board saw {:?}",
            d.saw.lock().unwrap()
        );
        thread::sleep(Duration::from_millis(20));
    }
    let saw = d.saw.lock().unwrap().clone();
    assert_eq!(
        saw.first(),
        Some(&Saw::Stop),
        "the port was let go without the brake-and-hold stop written first: {saw:?}"
    );
    d.finish();
}

/// #1523: a hub that dies takes the daemon's stderr with it, and its client connection: the daemon's line about the client leaving goes
/// into a dead pipe, and the daemon serves the next hub. A bare `eprintln!` there panicked the IPC thread, which is the daemon's main
/// thread, so the daemon exited.
#[test]
fn a_daemon_whose_stderr_is_gone_serves_the_next_client() {
    let _turn = daemon_turn();
    let mut d = BoardDaemon::start_with_stderr("stderr", BoardState::Off);
    d.lose_stderr();
    d.stream.shutdown(std::net::Shutdown::Both).unwrap();
    let mut next = None;
    let deadline = Instant::now() + Duration::from_secs(5);
    while next.is_none() && Instant::now() < deadline {
        thread::sleep(Duration::from_millis(50));
        next = UnixStream::connect(d.dir.join("sock")).ok();
    }
    let mut next =
        next.expect("the daemon no longer takes a client after its stderr and its client went");
    next.set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    assert!(
        await_link_up(&mut next, Duration::from_secs(5)),
        "the next client saw no link after the daemon's stderr went"
    );
    d.finish();
}

/// The daemon's link reader is paused as a whole process (SIGSTOP for 300 ms).
/// The pause must reach the host as one `thread_stall` of the real link, not
/// vanish because the next drain stamps the port as fresh (#1272). The board is
/// off: no TARGET is written, and no TARGET silence is reported.
#[test]
fn a_paused_daemon_reports_the_link_stall_once_it_runs_again() {
    let (targets, events) = paused_daemon("off", BoardState::Off);
    assert!(
        !stalls_of(&events, "real-link", 250.0).is_empty(),
        "no real-link thread_stall of 250 ms or more for the pause: {events:?}"
    );
    assert_eq!(targets, 0, "TARGETs written to a board that is off");
    assert!(
        stalls_of(&events, "target", 0.0).is_empty(),
        "a target silence reported for a board that is off: {events:?}"
    );
}

/// The same pause with the board on: the TARGETs stop with it, the silence the G474 holds on at FW_USB_QUIET (#945). It reaches the
/// host as a `thread_stall` of `target`, as host/base/stallwatch.py reported it in the Python runner (log:thread_stall, #1303).
#[test]
fn a_paused_daemon_driving_the_board_reports_the_target_silence() {
    let (targets, events) = paused_daemon("on", BoardState::On);
    assert!(targets > 0, "no TARGET reached the board before the pause");
    assert!(
        !stalls_of(&events, "target", 250.0).is_empty(),
        "no target thread_stall of 250 ms or more for the pause: {events:?}"
    );
}

/// max-physical-lab/stewart-platform-2-0#1499: with an emulator's link clock at 0.25, a link time the emulator holds (its world starved,
/// or paused) holds the loop that writes the TARGETs (it is paced on link time, #1485) and the board's clock alike: no TARGET silence on
/// the clock the G474 counts FW_USB_QUIET on, and none is reported (host/base/stallwatch.py watched the TARGETs on the link clock).
#[test]
fn a_link_time_the_emulator_holds_is_no_target_silence() {
    let _turn = daemon_turn();
    let mut d = BoardDaemon::start("held", BoardState::On, Some((100.0, 0.25)));
    let clock = d.clock.clone().unwrap();
    let before = d.targets();
    clock.set_scale(0.0);
    thread::sleep(Duration::from_millis(250));
    let held = d.targets() - before;
    clock.set_scale(0.25);
    let events = events_for(&mut d.stream, Duration::from_secs(1));
    let after = d.targets();
    d.finish();
    assert!(before > 0, "no TARGET reached the board before the hold");
    assert!(
        held < 10,
        "{held} TARGETs over 250 wall ms of a held link time: the loop did not wait for it"
    );
    assert!(
        after > before + held,
        "the TARGETs did not come back after the hold"
    );
    let target_holds: Vec<_> = events
        .iter()
        .filter(|ev| matches!(ev, IpcEvent::ThreadHold { thread, .. } if thread == "target"))
        .collect();
    assert!(
        target_holds.is_empty() && stalls_of(&events, "target", 0.0).is_empty(),
        "a held link time reported as a target silence: {events:?}"
    );
}

/// max-physical-lab/stewart-platform-2-0#1499: a TARGET silence while the daemon runs is watched on link time. The board holds after a
/// host silence (HEALTH host-quiet 1) for 400 wall ms while its emulator's link time runs at 0.25, so the daemon writes no TARGET for
/// ~100 link ms: the watch holds the silence while it is under way (the host's picture is asked for once it is HOLD_S of link time old)
/// and reports it as ~100 link ms once the TARGETs come back, not the wall's 400.
#[test]
fn a_target_silence_on_an_emulators_clock_is_held_and_measured_in_link_time() {
    let _turn = daemon_turn();
    let mut d = BoardDaemon::start("quiet", BoardState::On, Some((100.0, 0.25)));
    let before = d.targets();
    *d.quiet.lock().unwrap() = Some(1);
    thread::sleep(Duration::from_millis(400));
    let held = d.targets();
    *d.quiet.lock().unwrap() = Some(0);
    let events = events_for(&mut d.stream, Duration::from_secs(1));
    let after = d.targets();
    d.finish();
    assert!(before > 0, "no TARGET reached the board before its hold");
    assert!(
        after > held,
        "the TARGETs did not come back after the board's hold"
    );
    assert!(
        events
            .iter()
            .any(|ev| matches!(ev, IpcEvent::ThreadHold { thread, .. } if thread == "target")),
        "the target silence under way was never held: {events:?}"
    );
    let stalls = stalls_of(&events, "target", 0.0);
    assert!(
        !stalls.is_empty() && stalls.iter().all(|ms| (60.0..250.0).contains(ms)),
        "the board's hold is not a target silence of ~100 link ms: {stalls:?} in {events:?}"
    );
}

/// max-physical-lab/stewart-platform-2-0#1499: the TARGET silence is measured on link time. The daemon paused 300 wall ms while its
/// emulator's link time runs at 0.25 is a silence of ~75 link ms to the board, and is reported as that (the wall's 300 ms is not the
/// board's silence).
#[test]
fn a_paused_daemon_on_an_emulators_clock_reports_the_target_silence_in_link_time() {
    let _turn = daemon_turn();
    let mut d = BoardDaemon::start("scaled", BoardState::On, Some((100.0, 0.25)));
    let before = d.targets();
    d.pause(300);
    let events = events_for(&mut d.stream, Duration::from_secs(2));
    d.finish();
    assert!(before > 0, "no TARGET reached the board before the pause");
    let stalls = stalls_of(&events, "target", 0.0);
    assert!(
        !stalls.is_empty() && stalls.iter().all(|ms| (40.0..200.0).contains(ms)),
        "the pause's target silence is not ~75 link ms: {stalls:?} in {events:?}"
    );
}

fn open_pty() -> (RawFd, String) {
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
        turns: [0; LEGS],
        current: [CURRENT_DEFAULT; LEGS],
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
                    t: [stamp; LEGS],
                    q: q_cur,
                    state,
                    drives: [if state == BoardState::On {
                        DriveState::On
                    } else {
                        DriveState::Off
                    }; LEGS],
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
                rise: 200e-6,
                rebase: 1.0,
                clock: None,
                raw_base: raw_base_in(),
                raw_segment_bytes: SEGMENT_BYTES,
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
        turns: [0; LEGS],
        current: [CURRENT_DEFAULT; LEGS],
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
                    t: [stamp; LEGS],
                    q: q0,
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
                rise: 200e-6,
                rebase: 1.0,
                clock: None,
                raw_base: raw_base_in(),
                raw_segment_bytes: SEGMENT_BYTES,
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

/// What a steady-CONFIG test sets while its board runs (#1278). `reset` makes the board lose its config: it reports cfg 0 and never
/// adopts a CONFIG. `lag` makes its status stream stale. `configs` records each CONFIG that reaches the board after `reset`, with the
/// reference it names (#1513).
#[derive(Default)]
struct BoardKnobs {
    stop: AtomicBool,
    reset: AtomicBool,
    lag: AtomicBool,
    configs: Mutex<Vec<SentConfig>>,
}

/// A CONFIG the board read: (seq, when, its q_ref).
type SentConfig = (u16, Instant, Option<[Option<f32>; LEGS]>);

impl BoardKnobs {
    /// Counts a CONFIG only once the board is reset. The handshake's CONFIG is sent before `reset` is set, so it is not counted.
    fn record_config(&self, seq: u16, q_ref: Option<[Option<f32>; LEGS]>) {
        if self.reset.load(Ordering::Relaxed) {
            self.configs
                .lock()
                .unwrap()
                .push((seq, Instant::now(), q_ref));
        }
    }

    fn sent(&self) -> Vec<SentConfig> {
        self.configs.lock().unwrap().clone()
    }
}

/// A G474 stand-in that adopts the CONFIG the handshake gives it, then loses it on `reset`. Every CONFIG is answered ok.
fn spawn_board_that_loses_its_config(
    master_fd: RawFd,
    q: [f64; LEGS],
    want_crc: u32,
    knobs: Arc<BoardKnobs>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut ack: u16 = 0;
        let mut stamp = 0.0;
        let mut buf = [0u8; 2048];
        while !knobs.stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n > 0 {
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        unsafe {
                            libc::write(master_fd, a.as_ptr().cast(), a.len());
                        }
                    }
                    let reply = match msg {
                        WireMsg::Power(p) => {
                            ack = p.seq;
                            Reply {
                                seq: p.seq,
                                ok: true,
                                text: String::new(),
                            }
                        }
                        WireMsg::Config(c) => {
                            knobs.record_config(c.seq, c.q_ref);
                            Reply {
                                seq: c.seq,
                                ok: true,
                                text: String::new(),
                            }
                        }
                        _ => continue,
                    };
                    let rep = encode(&WireMsg::Reply(reply)).unwrap();
                    unsafe {
                        libc::write(master_fd, rep.as_ptr().cast(), rep.len());
                    }
                }
            }
            // The device stamp keeps up with the wall clock until the test lags it, then advances far more slowly.
            if knobs.lag.load(Ordering::Relaxed) {
                stamp += 0.000_001;
            } else {
                stamp = origin.elapsed().as_secs_f64();
            }
            let cfg = if knobs.reset.load(Ordering::Relaxed) {
                0
            } else {
                want_crc
            };
            seq = seq.wrapping_add(1);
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
                cfg,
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
    })
}

/// A daemon on a board that loses its config on `reset` (`spawn_board_that_loses_its_config`), and its client, linked.
struct SteadyRig {
    stream: UnixStream,
    knobs: Arc<BoardKnobs>,
    daemon_shutdown: Arc<AtomicBool>,
    daemon_handle: thread::JoinHandle<()>,
    board_handle: thread::JoinHandle<()>,
    sock_path: std::path::PathBuf,
}

impl SteadyRig {
    /// The board reads `q`; the daemon's spawn config names `q_ref`.
    fn start(name: &str, q: [f64; LEGS], q_ref: Option<[Option<f32>; LEGS]>) -> Self {
        let ik = symmetric_ik();
        let (master_fd, slave_path) = open_pty();
        let sock_path =
            std::env::temp_dir().join(format!("sp2-e2e-{name}-{}.sock", std::process::id()));
        let _ = fs::remove_file(&sock_path);
        let serial_cfg = SerialConfig {
            device: slave_path,
            expected_fw: Some(0xDEAD_BEEF),
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1, 1, 1, 1, 1, 1],
            turns: [0; LEGS],
            current: [CURRENT_DEFAULT; LEGS],
            q_ref,
            adoptable: Vec::new(),
            link_timeout_s: 0.2,
        };
        let want_crc = serial_cfg.expected_crc();
        let knobs = Arc::new(BoardKnobs::default());
        let board_handle =
            spawn_board_that_loses_its_config(master_fd, q, want_crc, Arc::clone(&knobs));
        let daemon_shutdown = Arc::new(AtomicBool::new(false));
        let d_sh = Arc::clone(&daemon_shutdown);
        let d_sock = sock_path.clone();
        let raw_base = raw_base_in();
        let (result_tx, result_rx) = std::sync::mpsc::channel();
        let daemon_handle = thread::spawn(move || {
            let res = run_daemon(
                DaemonOptions {
                    sock_path: d_sock,
                    serial: serial_cfg,
                    ik,
                    lash: None,
                    rate_hz: 400.0,
                    rise: 200e-6,
                    rebase: 1.0,
                    clock: None,
                    raw_base,
                    raw_segment_bytes: SEGMENT_BYTES,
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
        Self {
            stream,
            knobs,
            daemon_shutdown,
            daemon_handle,
            board_handle,
            sock_path,
        }
    }

    /// The daemon's answer to `cmd`, whose id is `id`: (ok, text).
    fn rpc(&mut self, id: u64, cmd: &IpcCommand) -> (bool, String) {
        let json = serde_json::to_vec(cmd).unwrap();
        write_ipc_frame(&mut self.stream, KIND_JSON_CMD, &json).unwrap();
        let got = await_event(
            &mut self.stream,
            |e| matches!(e, IpcEvent::Reply { id: got, .. } if *got == id),
            Duration::from_secs(2),
        );
        let Some(IpcEvent::Reply { ok, text, .. }) = got else {
            unreachable!("no reply to {id}: {got:?}");
        };
        (ok, text)
    }

    fn finish(self) {
        drop(self.stream);
        self.daemon_shutdown.store(true, Ordering::Release);
        self.knobs.stop.store(true, Ordering::Release);
        self.daemon_handle.join().unwrap();
        self.board_handle.join().unwrap();
        let _ = fs::remove_file(&self.sock_path);
    }
}

/// The steady CONFIG (#1278). A board that has lost its config is sent one about every CONFIG_RESEND_S (0.2 s), and each one is
/// acked (config_reply ok). With `stale`, the status stream lags too: its statuses carry qok 0, and the resend must still go out.
fn the_steady_config_is_resent_about_every_0_2_s(stale: bool) {
    let _turn = daemon_turn();
    let q0 = symmetric_ik().solve(&ZERO_POSE, None, None).unwrap();
    let name = if stale { "steady-stale" } else { "steady" };
    let mut rig = SteadyRig::start(name, q0, None);

    // From here every status says cfg 0, so the steady supervision has to resend the CONFIG on its own.
    rig.knobs.reset.store(true, Ordering::Relaxed);
    if stale {
        rig.knobs.lag.store(true, Ordering::Relaxed);
    }
    let deadline = Instant::now() + Duration::from_millis(2500);
    let mut acks: Vec<(u16, bool)> = Vec::new();
    let mut saw_stale = false;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(&mut rig.stream) {
            match kind {
                KIND_JSON_EVENT => {
                    if let IpcEvent::ConfigReply { seq, ok, .. } =
                        serde_json::from_slice::<IpcEvent>(&payload).unwrap()
                    {
                        acks.push((seq, ok));
                    }
                }
                KIND_BIN_TELEMETRY => {
                    let snap = TelemetrySnapshot::from_bytes(&payload).unwrap();
                    // qok 0 while linked (flags bit 0 is link_up): a stale status was published to the host.
                    saw_stale |= snap.flags & 1 != 0 && snap.qok == 0;
                }
                _ => {}
            }
        }
    }

    let sent = rig.knobs.sent();
    let slowest_gap = sent
        .windows(2)
        .map(|w| (w[1].1 - w[0].1).as_secs_f64())
        .fold(0.0_f64, f64::max);
    assert!(
        (7..=16).contains(&sent.len()),
        "{} steady CONFIGs in 2.5 s; expected one about every 0.2 s (7 to 16)",
        sent.len()
    );
    assert!(
        slowest_gap <= 0.6,
        "a steady CONFIG came {slowest_gap:.3} s after the one before; expected about 0.2 s"
    );
    assert!(
        acks.iter().all(|&(_, ok)| ok) && acks.len() + 1 >= sent.len(),
        "config_reply events {acks:?} for {} CONFIGs: each must be acked ok",
        sent.len()
    );
    if stale {
        assert!(
            saw_stale,
            "the status stream never went stale (no qok 0 telemetry)"
        );
    }
    rig.finish();
}

#[test]
fn a_steady_config_is_resent_about_every_0_2_s_and_each_is_acked() {
    the_steady_config_is_resent_about_every_0_2_s(false);
}

#[test]
fn a_steady_config_is_still_resent_while_the_status_stream_is_stale() {
    the_steady_config_is_resent_about_every_0_2_s(true);
}

/// #1513: a CONFIG the daemon resends to a board that lost its config (a G474 reboot) names the reference the host last sent (`q_ref`),
/// not the one the daemon was spawned with and not the board's own reads. After a rezero the spawn's reference is a whole turn off; after
/// a relabel the reads are, and the board picks each leg's whole turn nearest the reference (firmware fw_turn.c). A reference the CONFIG
/// cannot carry is refused and the last good one kept.
#[test]
fn a_resent_config_names_the_reference_the_host_last_sent_never_the_reads() {
    let _turn = daemon_turn();
    let q0 = symmetric_ik().solve(&ZERO_POSE, None, None).unwrap();
    let spawn = [Some(0.05_f32); LEGS];
    let host: [Option<f32>; LEGS] = [
        Some(0.3),
        Some(-0.3),
        None,
        Some(0.2),
        Some(-0.2),
        Some(0.1),
    ];
    for (r, h) in q0.iter().zip(host.iter().flatten()) {
        assert!(
            (f64::from(*h) - r).abs() > 0.05,
            "a read {r} too near the host's {h} to tell them apart"
        );
    }
    let mut rig = SteadyRig::start("qref", q0, Some(spawn));
    let set = |id, q_ref| IpcCommand::QRef { id, q_ref };
    assert_eq!(
        rig.rpc(41, &set(41, host)),
        (true, "q_ref: 5 leg(s)".to_string())
    );
    let (ok, text) = rig.rpc(42, &set(42, [Some(100.0); LEGS]));
    assert!(
        !ok && text.starts_with("q_ref: each entry null or finite"),
        "{ok} {text}"
    );

    rig.knobs.reset.store(true, Ordering::Relaxed);
    let _ = events_for(&mut rig.stream, Duration::from_millis(700));
    let sent = rig.knobs.sent();
    assert!(
        !sent.is_empty(),
        "the board that lost its config was sent no CONFIG"
    );
    for (seq, _, q_ref) in &sent {
        assert_eq!(
            *q_ref,
            Some(host),
            "CONFIG {seq} named {q_ref:?}, not the host's reference"
        );
    }
    rig.finish();
}

/// A G474 stand-in. It answers every POWER, and streams STATUS with its `state` and its drives on, unless `silent` (a dropped
/// link). `stops` counts the POWER(stop) frames it gets. A Stop changes its state only where a test asks for it
/// (`on_stop_becomes`); otherwise a test sets the state, to model the board coming back in another state.
struct FakeBoard {
    silent: AtomicBool,
    stop: AtomicBool,
    stops: AtomicUsize,
    /// The TARGETs it has read.
    targets: AtomicUsize,
    state: Mutex<BoardState>,
    stop_to: Mutex<Option<BoardState>>,
}

impl FakeBoard {
    fn new(state: BoardState) -> Self {
        Self {
            silent: AtomicBool::new(false),
            stop: AtomicBool::new(false),
            stops: AtomicUsize::new(0),
            targets: AtomicUsize::new(0),
            state: Mutex::new(state),
            stop_to: Mutex::new(None),
        }
    }

    fn set_state(&self, state: BoardState) {
        *self.state.lock().unwrap() = state;
    }

    /// Every POWER(stop) that reaches the board leaves it in `state`, as the firmware's Stop does (a Stop from On ends in
    /// Stopped).
    fn on_stop_becomes(&self, state: BoardState) {
        *self.stop_to.lock().unwrap() = Some(state);
    }

    fn stops(&self) -> usize {
        self.stops.load(Ordering::Relaxed)
    }
}

fn spawn_fake_board(
    master_fd: RawFd,
    q: [f64; LEGS],
    want_crc: u32,
    board: Arc<FakeBoard>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut buf = [0u8; 2048];
        while !board.stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n > 0 {
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        unsafe {
                            libc::write(master_fd, a.as_ptr().cast(), a.len());
                        }
                    }
                    if let WireMsg::Target(_) = msg {
                        board.targets.fetch_add(1, Ordering::Relaxed);
                    }
                    if let WireMsg::Power(p) = msg {
                        if p.action == PowerAction::Stop {
                            board.stops.fetch_add(1, Ordering::Relaxed);
                            if let Some(next) = *board.stop_to.lock().unwrap() {
                                *board.state.lock().unwrap() = next;
                            }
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
                }
            }
            if !board.silent.load(Ordering::Relaxed) {
                seq = seq.wrapping_add(1);
                let stamp = origin.elapsed().as_secs_f64();
                let st = encode(&WireMsg::Status(StatusMsg {
                    seq,
                    status: Status {
                        t: [stamp; LEGS],
                        q,
                        state: *board.state.lock().unwrap(),
                        drives: [DriveState::On; LEGS],
                        fault: None,
                        clearable: false,
                        now: stamp,
                        off: 0.0,
                        back_mask: None,
                    },
                    fw: 0xDEAD_BEEF,
                    cfg: want_crc,
                    tgt: 0,
                    ack: 0,
                    qok: QOK_ALL,
                }))
                .unwrap();
                unsafe {
                    libc::write(master_fd, st.as_ptr().cast(), st.len());
                }
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
    })
}

/// #1425, case 1: the operator's Stop is raised while the link is down, and the board comes back still faulted with its drives
/// on. The handshake sends no startup stop for a Fault (`need_stop` covers On, Enabling and a booting board with drives on), so
/// the stop reaches the board only if the daemon re-sends the stop it still owes.
#[test]
fn a_stop_raised_during_an_outage_reaches_a_faulted_board_on_reconnect() {
    let _turn = daemon_turn();
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let (master_fd, slave_path) = open_pty();
    let sock_path =
        std::env::temp_dir().join(format!("sp2-e2e-outage-{}.sock", std::process::id()));
    let _ = fs::remove_file(&sock_path);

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

    let board = Arc::new(FakeBoard::new(BoardState::Fault));
    let board_handle = spawn_fake_board(master_fd, q0, want_crc, Arc::clone(&board));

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
                rise: 200e-6,
                rebase: 1.0,
                clock: None,
                raw_base: raw_base_in(),
                raw_segment_bytes: SEGMENT_BYTES,
            },
            d_sh,
        );
    });

    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(10)),
        "the link never came up"
    );

    // The link drops: the board goes silent.
    board.silent.store(true, Ordering::Relaxed);
    assert!(
        await_event(
            &mut stream,
            |e| matches!(e, IpcEvent::LinkState { up: false, .. }),
            Duration::from_secs(5)
        )
        .is_some(),
        "the drop was never reported"
    );

    // The operator's Stop, raised while the link is down; the serial thread is still failing its handshake. The client keeps
    // reading through every wait: the daemon drops a client whose writes stall (ipc.rs write_frame_bounded), and that drop
    // latches the emergency stop, a stop this test must not count.
    let stop_json = serde_json::to_vec(&IpcCommand::Stop { id: 7 }).unwrap();
    write_ipc_frame(&mut stream, KIND_JSON_CMD, &stop_json).unwrap();
    let _ = await_event(&mut stream, |_| false, Duration::from_millis(300));

    // The board comes back, still faulted with its drives on.
    let before = board.stops.load(Ordering::Relaxed);
    board.silent.store(false, Ordering::Relaxed);
    let up = await_event(
        &mut stream,
        |e| matches!(e, IpcEvent::LinkState { up: true, .. }),
        Duration::from_secs(6),
    );
    // #1565: the reconnect's link-up report (a live event: the client is connected) names the board's fw and the expected one, both 0xDEADBEEF
    // here. The call site in serial_io.rs must carry them, not only the formatter.
    assert!(
        matches!(&up, Some(IpcEvent::LinkState { reason, .. })
            if reason.as_str() == "connected: board fw 0xdeadbeef, expected 0xdeadbeef"),
        "the link-up report must name the board's fw and the expected one: {up:?}"
    );
    let deadline = Instant::now() + Duration::from_secs(2);
    while board.stops.load(Ordering::Relaxed) == before && Instant::now() < deadline {
        let _ = await_event(&mut stream, |_| false, Duration::from_millis(20));
    }
    let after = board.stops.load(Ordering::Relaxed);

    drop(stream);
    daemon_shutdown.store(true, Ordering::Release);
    board.stop.store(true, Ordering::Release);
    daemon_handle.join().unwrap();
    board_handle.join().unwrap();
    let _ = fs::remove_file(&sock_path);
    assert!(
        after > before,
        "no POWER(stop) reached the faulted board after the link came back: the stop raised during the outage was lost"
    );
}

/// The link-loss deadline of a `Rig`'s daemon (SerialConfig.link_timeout_s): past it the daemon reports the link lost, so a Stop it has
/// not written by then is a stop the daemon's own supervision would call late.
const RIG_LINK_TIMEOUT_S: f64 = 0.2;

/// One daemon on its own pty, with a `FakeBoard` on the far side and the operator's socket. Dropping it shuts both down.
struct Rig {
    stream: UnixStream,
    board: Arc<FakeBoard>,
    board_handle: Option<thread::JoinHandle<()>>,
    shutdown: Arc<AtomicBool>,
    daemon: Option<thread::JoinHandle<()>>,
    sock_path: std::path::PathBuf,
}

impl Rig {
    /// A daemon whose board reports `state`, with its drives on. `silent` starts the board with no STATUS: the link stays down
    /// until `restore_link`.
    fn start(name: &str, state: BoardState, silent: bool) -> Self {
        // The raw link log is on, as REAL runs (realsession raw = kind != "emu"): the serial thread does its raw-log work on every pass
        // before it writes a stop, so a test about what the daemon does for the board runs with it.
        let raw_base = raw_base_in();
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let (master_fd, slave_path) = open_pty();
        let sock_path =
            std::env::temp_dir().join(format!("sp2-e2e-{name}-{}.sock", std::process::id()));
        let _ = fs::remove_file(&sock_path);

        let serial_cfg = SerialConfig {
            device: slave_path,
            expected_fw: Some(0xDEAD_BEEF),
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1, 1, 1, 1, 1, 1],
            turns: [0; LEGS],
            current: [CURRENT_DEFAULT; LEGS],
            q_ref: None,
            adoptable: Vec::new(),
            link_timeout_s: RIG_LINK_TIMEOUT_S,
        };
        let want_crc = serial_cfg.expected_crc();

        let board = Arc::new(FakeBoard::new(state));
        board.silent.store(silent, Ordering::Relaxed);
        let board_handle = spawn_fake_board(master_fd, q0, want_crc, Arc::clone(&board));

        let shutdown = Arc::new(AtomicBool::new(false));
        let d_sh = Arc::clone(&shutdown);
        let d_sock = sock_path.clone();
        let daemon = thread::spawn(move || {
            let _ = run_daemon(
                DaemonOptions {
                    sock_path: d_sock,
                    serial: serial_cfg,
                    ik,
                    lash: None,
                    rate_hz: 400.0,
                    rise: 200e-6,
                    rebase: 1.0,
                    clock: None,
                    raw_base,
                    raw_segment_bytes: SEGMENT_BYTES,
                },
                d_sh,
            );
        });

        let stream = connect_when_listening(&sock_path);
        stream
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        Self {
            stream,
            board,
            board_handle: Some(board_handle),
            shutdown,
            daemon: Some(daemon),
            sock_path,
        }
    }

    /// Waits for the first bring-up on the streamed telemetry flag (bit0). A LinkState up is a one-shot event that can precede
    /// this client's connect, so the first link is not awaited on it.
    fn wait_for_first_link(&mut self) {
        assert!(
            await_link_up(&mut self.stream, Duration::from_secs(10)),
            "the link never came up"
        );
    }

    /// Waits for the daemon to report the link up or down. The reads keep the daemon's client writes flowing.
    fn wait_for_link(&mut self, up: bool) -> bool {
        await_event(
            &mut self.stream,
            |e| matches!(e, IpcEvent::LinkState { up: u, .. } if *u == up),
            Duration::from_secs(10),
        )
        .is_some()
    }

    /// The link is down: the board goes silent, and the daemon reports it.
    fn drop_link(&mut self) {
        self.board.silent.store(true, Ordering::Relaxed);
        assert!(self.wait_for_link(false), "the drop was never reported");
        self.settle();
    }

    /// The board is back: STATUS flows again, and the daemon reports the link up.
    fn restore_link(&mut self) {
        self.board.silent.store(false, Ordering::Relaxed);
        assert!(self.wait_for_link(true), "the link never came back");
    }

    /// Lets the daemon's last writes reach the board and drains the events, so a count taken after is settled.
    fn settle(&mut self) {
        let _ = await_event(&mut self.stream, |_| false, Duration::from_millis(300));
    }

    /// The operator's Stop, as a client frame.
    fn stop_over_ipc(&mut self, id: u64) {
        let cmd = serde_json::to_vec(&IpcCommand::Stop { id }).unwrap();
        write_ipc_frame(&mut self.stream, KIND_JSON_CMD, &cmd).unwrap();
        self.settle();
    }

    /// An Enable, as a client frame. The board's reply comes back as an event with this id.
    fn enable_over_ipc(&mut self, id: u64) {
        let cmd = serde_json::to_vec(&IpcCommand::Power {
            id,
            action: "enable".to_string(),
            leg: None,
        })
        .unwrap();
        write_ipc_frame(&mut self.stream, KIND_JSON_CMD, &cmd).unwrap();
    }

    /// The reply to command `id`, or `None` past `within`.
    fn reply_to(&mut self, id: u64, within: Duration) -> Option<IpcEvent> {
        await_event(
            &mut self.stream,
            |e| matches!(e, IpcEvent::Reply { id: i, .. } if *i == id),
            within,
        )
    }

    /// How long the board takes to count one more stop after the operator's Stop frame is written, or `None` past 2 s. The reads keep
    /// the daemon's client writes flowing, as `wait_for_stops` does.
    fn stop_latency(&mut self, id: u64) -> Option<Duration> {
        let before = self.board.stops();
        let cmd = serde_json::to_vec(&IpcCommand::Stop { id }).unwrap();
        let sent = Instant::now();
        write_ipc_frame(&mut self.stream, KIND_JSON_CMD, &cmd).unwrap();
        while sent.elapsed() < Duration::from_secs(2) {
            if self.board.stops() > before {
                return Some(sent.elapsed());
            }
            let _ = await_event(&mut self.stream, |_| false, Duration::from_millis(2));
        }
        None
    }

    /// Waits up to 2 s for the board to have counted `at_least` stops, and returns its count.
    fn wait_for_stops(&mut self, at_least: usize) -> usize {
        let deadline = Instant::now() + Duration::from_secs(2);
        while self.board.stops() < at_least && Instant::now() < deadline {
            let _ = await_event(&mut self.stream, |_| false, Duration::from_millis(20));
        }
        self.board.stops()
    }
}

impl Drop for Rig {
    fn drop(&mut self) {
        let _ = self.stream.shutdown(std::net::Shutdown::Both);
        self.shutdown.store(true, Ordering::Release);
        self.board.stop.store(true, Ordering::Release);
        if let Some(daemon) = self.daemon.take() {
            let _ = daemon.join();
        }
        if let Some(board) = self.board_handle.take() {
            let _ = board.join();
        }
        let _ = fs::remove_file(&self.sock_path);
    }
}

/// A TARGET silence ends when the board is seen not on (log:thread_stall, #1303): the engine writes no TARGET then and the board waits
/// for none, so the time since the last one is no silence of the host's. A board that goes off from on is not reported, at HOLD_S or
/// at the 1 s `open` report.
#[test]
fn a_board_that_goes_off_ends_the_target_silence_unreported() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("tgt-off", BoardState::Off, false);
    rig.wait_for_first_link();
    rig.board.set_state(BoardState::On);
    let _ = events_for(&mut rig.stream, Duration::from_millis(300));
    let written = rig.board.targets.load(Ordering::Relaxed);
    assert!(written > 0, "no TARGET reached the board while it was on");
    rig.board.set_state(BoardState::Off);
    let events = events_for(&mut rig.stream, Duration::from_millis(1500));
    assert!(
        stalls_of(&events, "target", 0.0).is_empty(),
        "a target silence reported after the board went off: {events:?}"
    );
    assert!(
        !events
            .iter()
            .any(|ev| matches!(ev, IpcEvent::ThreadHold { thread, .. } if thread == "target")),
        "a target hold after the board went off: {events:?}"
    );
}

/// #1425, the loss brake: a driving link drops with no operator Stop, and the board returns faulted with its drives on. The
/// brake the loss raised may not reach the board, so the stop stays owed until the reconnect writes it.
#[test]
fn a_driving_link_lost_without_an_operator_stop_brakes_the_board_on_reconnect() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("loss", BoardState::Fault, false);
    rig.wait_for_first_link();
    rig.board.set_state(BoardState::On);
    rig.drop_link();
    let before = rig.board.stops();
    rig.board.set_state(BoardState::Fault);
    rig.restore_link();
    let after = rig.wait_for_stops(before + 1);
    assert!(
        after > before,
        "no POWER(stop) reached the faulted board after the link came back: the brake the loss raised was lost"
    );
}

/// #1425, the operator's Stop alone: the link had never come up when the Stop was raised, so no loss raised a brake. The
/// Stop reaches the board on the first connection that comes up.
#[test]
fn a_stop_raised_before_the_link_ever_came_up_reaches_the_board_when_it_does() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("never-up", BoardState::Fault, true);
    rig.stop_over_ipc(7);
    let before = rig.board.stops();
    rig.restore_link();
    let after = rig.wait_for_stops(before + 1);
    assert!(
        after > before,
        "no POWER(stop) reached the board that came up after the Stop was raised: the Stop raised while the link was down was lost"
    );
}

/// #1425, control: the board comes back still On. Its handshake sends a startup stop, and that stop takes the board to Stopped,
/// which discharges the owed stop. The board gets one stop on the new connection, and no second one.
#[test]
fn a_board_still_on_at_reconnect_gets_one_stop_on_the_new_connection() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("still-on", BoardState::Fault, false);
    rig.wait_for_first_link();
    rig.board.set_state(BoardState::On);
    rig.board.on_stop_becomes(BoardState::Stopped);
    rig.drop_link();
    rig.board.set_state(BoardState::On);
    rig.stop_over_ipc(7);
    let before = rig.board.stops();
    rig.restore_link();
    rig.wait_for_stops(before + 1);
    rig.settle();
    assert_eq!(
        rig.board.stops(),
        before + 1,
        "a board that came back On must get the handshake's stop and no other: the stop it took is not owed again"
    );
}

/// #1425: an operator's Stop on a live link reaches the board at once, on the connection that is up (the flush path).
#[test]
fn a_stop_raised_on_a_connected_link_reaches_the_board_at_once() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("connected", BoardState::Fault, false);
    rig.wait_for_first_link();
    let before = rig.board.stops();
    rig.stop_over_ipc(7);
    let after = rig.wait_for_stops(before + 1);
    assert!(
        after > before,
        "a Stop raised on a live link never reached the board: {after} stops, {before} before"
    );
}

/// #1425, F2: the board comes back Stopped, its drives held on. A Stop ends in Stopped with the drives braked (fw_power.c), so
/// the board has taken the owed stop: no second one is written, and a command on the new connection is answered, not refused.
#[test]
fn a_board_stopped_on_reconnect_takes_the_owed_stop_and_later_commands_pass() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("stopped", BoardState::Fault, false);
    rig.wait_for_first_link();
    rig.drop_link();
    rig.stop_over_ipc(7);
    rig.board.set_state(BoardState::Stopped);
    let before = rig.board.stops();
    rig.restore_link();
    rig.enable_over_ipc(1);
    let reply = rig.reply_to(1, Duration::from_secs(2));
    assert!(
        matches!(reply, Some(IpcEvent::Reply { ok: true, .. })),
        "the command on the new connection was refused, not answered: {reply:?}"
    );
    rig.settle();
    assert_eq!(
        rig.board.stops(),
        before,
        "a board that had taken the stop was sent it again"
    );
}

/// The configuration REAL runs in: the raw link log on. The daemon's serial thread then also watches the log's health on every pass
/// (`Silence::observe`), and that pass sits before the thread writes the stop. A stop the pass delayed would reach the board
/// after the daemon's own link-loss deadline (RIG_LINK_TIMEOUT_S).
/// #1303: the stop of a client that left is written after its session ended, so no client is there to hear its outcome. The next client
/// is told it first: a host restarted after a crash logs the stop its predecessor's end caused.
#[test]
fn the_next_client_is_told_the_outcome_of_the_stop_a_departed_client_caused() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("eof", BoardState::Fault, false);
    rig.wait_for_first_link();
    let before = rig.board.stops();
    rig.stream.shutdown(std::net::Shutdown::Both).unwrap();
    // The board takes the stop while no client is connected; then the next client connects.
    let deadline = Instant::now() + Duration::from_secs(2);
    while rig.board.stops() == before && Instant::now() < deadline {
        thread::sleep(Duration::from_millis(5));
    }
    assert!(
        rig.board.stops() > before,
        "no POWER(stop) reached the board after the client left"
    );
    thread::sleep(Duration::from_millis(100));
    rig.stream = connect_when_listening(&rig.sock_path);
    rig.stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    let told = await_event(
        &mut rig.stream,
        |e| matches!(e, IpcEvent::StopOutcome { .. }),
        Duration::from_secs(2),
    );
    assert!(
        matches!(
            &told,
            Some(IpcEvent::StopOutcome { cause, ok: true, refused: false, .. }) if cause.as_str() == "client_eof"
        ),
        "the next client was not told the departed client's stop: {told:?}"
    );
}

#[test]
fn a_stop_on_a_live_link_beats_the_link_loss_deadline_with_the_raw_log_on() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("stop-raw-live", BoardState::Fault, false);
    rig.wait_for_first_link();
    let took = rig
        .stop_latency(7)
        .expect("the Stop never reached the board");
    assert!(
        took.as_secs_f64() < RIG_LINK_TIMEOUT_S,
        "the Stop took {took:?} to reach the board with the raw log on: past the {RIG_LINK_TIMEOUT_S} s link-loss deadline"
    );
}

/// #1425 with the raw log on: the stop raised during an outage is written when the link comes back, and the serial thread's
/// raw-log pass may not hold it past the link-loss deadline.
#[test]
fn a_stop_owed_across_an_outage_beats_the_link_loss_deadline_with_the_raw_log_on() {
    let _turn = daemon_turn();
    let mut rig = Rig::start("stop-raw-owed", BoardState::Fault, false);
    rig.wait_for_first_link();
    rig.board.set_state(BoardState::On);
    rig.drop_link();
    rig.stop_over_ipc(7);
    rig.board.set_state(BoardState::Fault);
    let before = rig.board.stops();
    rig.restore_link();
    let back = Instant::now();
    while rig.board.stops() <= before && back.elapsed() < Duration::from_secs(2) {
        let _ = await_event(&mut rig.stream, |_| false, Duration::from_millis(2));
    }
    assert!(
        rig.board.stops() > before,
        "the stop owed across the outage never reached the board"
    );
    assert!(
        back.elapsed().as_secs_f64() < RIG_LINK_TIMEOUT_S,
        "the owed stop took {:?} after the link came back with the raw log on: past the {RIG_LINK_TIMEOUT_S} s link-loss deadline",
        back.elapsed()
    );
}

/// What a finite recording board has done so far, for a test that waits until the daemon has drained the board's whole
/// stream (#1688): the bytes written to the pty, and whether the stream is over.
#[derive(Clone, Default)]
struct BoardMark {
    written: Arc<AtomicUsize>,
    finished: Arc<AtomicBool>,
}

/// The fake board of the raw-log tests: answers POWER, streams STATUS, and keeps the bytes it wrote and the bytes it read.
/// `status_frames`: it streams that many STATUS frames and then only answers (a finite stream a test can wait out and compare
/// whole); `None`: it streams until stopped. `mark`: the board's progress, when a test waits on it.
fn spawn_recording_board(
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
/// A fake board's answer to the daemon's connect probe (MPWR_QUERY, max-physical-lab/stewart-platform-2-0#1484): the supply is on.
fn probe_answer(msg: &WireMsg) -> Option<Vec<u8>> {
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

fn write_board(master_fd: RawFd, bytes: &[u8], written: &mut Vec<u8>, mark: Option<&BoardMark>) {
    let n = unsafe { libc::write(master_fd, bytes.as_ptr().cast(), bytes.len()) };
    if n > 0 {
        written.extend_from_slice(&bytes[..n as usize]);
        if let Some(m) = mark {
            m.written.store(written.len(), Ordering::Relaxed);
        }
    }
}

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

/// How long a test waits for a daemon's socket to listen. The daemon spawns its threads before it binds
/// (`run_daemon` in lib.rs), so on a loaded runner the bind can take seconds of wall time while the test
/// thread is simply not scheduled: a fixed try count judged that scheduling luck, not the daemon (#1681:
/// three tests panicked here under full-suite load while passing alone). The wait judges on the connect
/// succeeding; this is only the bound that ends a daemon that never listens. Half the turn budget, so a
/// wedged start still fails inside the turn the watchdog names.
const CONNECT_BUDGET: Duration = Duration::from_secs(60);

/// Connects to the daemon's socket once it listens, or gives up after `within`.
fn try_connect_until(sock_path: &std::path::Path, within: Duration) -> Option<UnixStream> {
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
fn connect_when_listening(sock_path: &std::path::Path) -> UnixStream {
    let stream = try_connect_until(sock_path, CONNECT_BUDGET);
    assert!(
        stream.is_some(),
        "connect to sp2-daemon unix socket at {sock_path:?}"
    );
    stream.unwrap()
}

/// Reads IPC events as JSON until one matches or `within` passes.
fn await_json_event(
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
type RawRun = (
    thread::JoinHandle<(Vec<u8>, Vec<u8>)>,
    Arc<AtomicBool>,
    thread::JoinHandle<std::io::Result<()>>,
    Arc<AtomicBool>,
);

/// A daemon over a fresh pty with a recording board, its raw log under `dir`.
fn start_raw_logged_daemon(dir: &std::path::Path) -> RawRun {
    start_raw_logged_daemon_with(dir, SEGMENT_BYTES, None)
}

/// As [`start_raw_logged_daemon`], with the raw log's segments rotating at `raw_segment_bytes`.
fn start_raw_logged_daemon_rotating(dir: &std::path::Path, raw_segment_bytes: u64) -> RawRun {
    start_raw_logged_daemon_with(dir, raw_segment_bytes, None)
}

/// As [`start_raw_logged_daemon_rotating`], with a board that streams `status_frames` STATUS frames and then goes quiet.
fn start_raw_logged_daemon_with(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
    status_frames: Option<usize>,
) -> RawRun {
    start_raw_logged_daemon_marked(dir, raw_segment_bytes, status_frames, None)
}

/// As [`start_raw_logged_daemon_with`], with the board's progress kept in the returned mark, for a test that waits until
/// the daemon has drained the board's finite stream (#1688).
fn start_raw_logged_daemon_finite(
    dir: &std::path::Path,
    raw_segment_bytes: u64,
    status_frames: Option<usize>,
) -> (RawRun, BoardMark) {
    let mark = BoardMark::default();
    let run =
        start_raw_logged_daemon_marked(dir, raw_segment_bytes, status_frames, Some(mark.clone()));
    (run, mark)
}

fn start_raw_logged_daemon_marked(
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
fn raw_base_in() -> Option<std::path::PathBuf> {
    Some(raw_test_dir().join("link.jsonl.raw"))
}

/// A fresh directory for one test's daemon socket and raw log. The name carries no test name on purpose: a
/// unix socket path is capped (104 bytes including the NUL on macOS), and jobdesk's TMPDIR on a loaded node
/// is already 66 chars, so `sp2-e2e-raw-live-anchor-<pid>/daemon.sock` (108) made the daemon's bind fail in
/// its thread while the test waited out its connect budget for a socket that would never appear (#1681).
/// The pid separates concurrent test binaries on one node, the counter tests within this one.
static RAW_DIR_SEQ: AtomicUsize = AtomicUsize::new(0);

fn raw_test_dir() -> std::path::PathBuf {
    let seq = RAW_DIR_SEQ.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("s2e-{}-{seq}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

#[test]
fn the_raw_log_holds_every_byte_that_crossed_the_serial_link() {
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    // The board writes 100 STATUS frames (about 0.25 s at 2 ms apiece) and goes quiet: what the daemon reads is then a whole,
    // known stream, and the log must hold all of it, not a prefix.
    let ((board, board_stop, daemon, daemon_shutdown), board_mark) =
        start_raw_logged_daemon_finite(&dir, SEGMENT_BYTES, Some(100));
    let mut stream = connect_when_listening(&sock_path);
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    assert!(
        await_link_up(&mut stream, Duration::from_secs(5)),
        "the link never came up"
    );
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

/// The daemon is the one that asks the ESP for the ranges the moving-gyro alarm reads at (#1617): once as the connection begins, not again
/// before the retry while the board has not answered.
#[test]
fn a_connected_daemon_asks_the_esp_for_the_imu_ranges_once() {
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
    let asks = Decoder::new()
        .feed(&received)
        .into_iter()
        .filter(|m| matches!(m, WireMsg::Aux(a) if a.text == "imu cfg 1 1 3"))
        .count();
    assert_eq!(asks, 1, "the daemon asked {asks} times in one second");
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
    use std::os::unix::fs::PermissionsExt;
    let _turn = daemon_turn();
    let dir = raw_test_dir();
    let sock_path = dir.join("daemon.sock");
    let (board, board_stop, daemon, daemon_shutdown) = start_raw_logged_daemon_rotating(&dir, 2048);
    let mut client = connect_when_listening(&sock_path);
    client
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    // Segment 0 is open. A folder nobody may write to stops the next segment from opening, so the log fails at its rotation.
    assert_eq!(
        await_raw_segments(&mut client, 1, Duration::from_secs(10)),
        vec![0]
    );
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o500)).unwrap();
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
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).unwrap();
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
            turns: [0; LEGS],
            current: [CURRENT_DEFAULT; LEGS],
            q_ref: None,
            adoptable: Vec::new(),
            link_timeout_s: 0.2,
        },
        ik,
        lash: None,
        rate_hz: 400.0,
        rise: 200e-6,
        rebase: 1.0,
        clock: None,
        raw_base: Some(blocker.join("link.jsonl.raw")),
        raw_segment_bytes: SEGMENT_BYTES,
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
    // The queue takes at most 128 KiB of tape, then the ring holds 2048 more samples. At 164 bytes per sample and 400 Hz,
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
