
use sp2_core::wire::*;
use sp2_daemon::protocol::*;
use std::fs;
use std::os::fd::RawFd;
use std::os::unix::net::UnixStream;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use sp2_core::LEGS;
use sp2_core::kin::ZERO_POSE;
use sp2_daemon::rawlog::SEGMENT_BYTES;
use sp2_daemon::serial_io::SerialConfig;
use sp2_daemon::{DaemonOptions, run_daemon};

use super::harness::*;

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

