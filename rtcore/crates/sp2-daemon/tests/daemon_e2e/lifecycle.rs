use std::io::Read;

use sp2_core::wire::*;
use sp2_daemon::protocol::*;
use std::fs;
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use sp2_core::LEGS;
use sp2_core::kin::ZERO_POSE;
use sp2_daemon::serial_io::SerialConfig;

use super::harness::*;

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
        Self::start_owned(name, state, link, How::Alone, Vec::new())
    }

    /// The daemon started by a shell the test can kill, as a host that dies leaves it (#1393): the shell runs it in the background in
    /// a process group of its own, says its pid and waits.
    fn start_under_a_shell(name: &str, state: BoardState) -> (Self, libc::pid_t) {
        let mut d = Self::start_owned(name, state, None, How::UnderAShell, Vec::new());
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
        Self::start_owned(name, state, None, How::StderrKept, Vec::new())
    }

    /// The daemon on a board that also sends the frames of `extra`, before each STATUS.
    fn start_with_frames(name: &str, state: BoardState, extra: Vec<u8>) -> Self {
        Self::start_owned(name, state, None, How::Alone, extra)
    }

    /// The hub's death as the daemon sees it on stderr: the pipe's read end gone, so its next line is EPIPE (Rust ignores SIGPIPE).
    fn lose_stderr(&mut self) {
        drop(
            self.err
                .take()
                .expect("a daemon started with its stderr kept"),
        );
    }

    fn start_owned(
        name: &str,
        state: BoardState,
        link: Option<(f64, f64)>,
        how: How,
        extra: Vec<u8>,
    ) -> Self {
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
            extra,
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

pub(super) fn stalled_health_stream() -> Vec<IpcEvent> {
    let mut d = BoardDaemon::start("stalled-health", BoardState::Off, None);
    *d.quiet.lock().unwrap() = Some(0);
    thread::sleep(Duration::from_millis(5500));
    events_for(&mut d.stream, Duration::from_millis(1600))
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

/// #1866: a board newer than the daemon sends frames it does not know (FDIAG to a daemon from before it). The link comes up over them
/// (`BoardDaemon::start_owned`) and stays up, and the board is driven all along: such a frame costs itself alone, never the link.
#[test]
fn a_frame_the_daemon_does_not_know_never_costs_the_link() {
    let _turn = daemon_turn();
    let unknown = frame(0xFE, &[1, 2, 3]).unwrap();
    let mut d = BoardDaemon::start_with_frames("newer", BoardState::On, unknown);
    let before = d.targets();
    let events = events_for(&mut d.stream, Duration::from_secs(1));
    let after = d.targets();
    d.finish();
    assert!(
        after > before + 100,
        "the board was not driven: {before} TARGETs, then {after}"
    );
    assert!(
        !events
            .iter()
            .any(|ev| matches!(ev, IpcEvent::LinkState { up: false, .. })),
        "the link went down over a frame the daemon does not know: {events:?}"
    );
}

/// #1866: what the board read at a follow fault is told to the client, whole.
#[test]
fn a_follow_diagnosis_of_the_board_reaches_the_client() {
    let _turn = daemon_turn();
    let diag = FollowDiag {
        n: 3,
        leg: 5,
        end: 1,
        hold: 1,
        t: 1.0,
        done: 1.0625,
        command: 2.0,
        read: 1.5,
        origin: 1.5,
        reads: vec![DiagRead {
            code: 0x32,
            asked: 1.0,
            answered: 1.0,
            data: vec![0xFF, 0xF9],
        }],
    };
    let bytes = encode(&WireMsg::FollowDiag(Box::new(diag))).unwrap();
    let mut d = BoardDaemon::start_with_frames("diag", BoardState::Off, bytes);
    let events = events_for(&mut d.stream, Duration::from_millis(300));
    d.finish();
    assert!(
        events.iter().any(|ev| matches!(ev, IpcEvent::FollowDiag(e)
            if e.n == 3 && e.leg == 5 && e.reads.len() == 1 && e.reads[0].data == "fff9")),
        "no follow_diag event: {events:?}"
    );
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
