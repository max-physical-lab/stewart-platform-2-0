use rtcore::AXES;
use rtcore::ZERO_POSE;
use rtcore::wire::*;
use rtdaemon::os_rt::HubClass;
use rtdaemon::protocol::*;
use rtdaemon::rawlog::SEGMENT_BYTES;
use rtdaemon::serial_io::SerialConfig;
use rtdaemon::{DaemonOptions, run_daemon};
use std::fs;
use std::os::fd::RawFd;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use super::harness::*;

#[path = "stop_owed/rig.rs"]
mod rig;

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
    q: [f64; AXES],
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
                        t: [stamp; AXES],
                        q,
                        state: *board.state.lock().unwrap(),
                        drives: [DriveState::On; AXES],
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
        turns: [0; AXES],
        current: [CURRENT_DEFAULT; AXES],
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
