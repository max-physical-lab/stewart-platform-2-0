//! Thread 3 (`ipc-bridge`): local Unix domain socket server bridging the
//! Python hub (`host/rtclient/`) to the lock-free `rtrb` queues.
//!
//! Client disconnect (`EOF`) immediately raises the atomic `estop` flag so
//! `rt-tick` brakes and holds within one 1.25 ms tick. The flag holds the stop's cause (`StopCause`, #1303).

use std::collections::{HashMap, VecDeque};
use std::fs;
use std::io;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{FileTypeExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::{Consumer, Producer};
use sp2_core::engine::EngineCmd;
use sp2_core::kin::CrankIK;

use crate::client_out::{ClientOut, OUT_QUEUE_BYTES};
use crate::diag::warn;
use crate::event_tx::EventTx;
use crate::health_ring::DropOldestRing;
use crate::link_clock::LinkTime;
use crate::protocol::*;
use crate::rawlog::{AnchorLog, RawAnchor};
use crate::rt_loop::StagedTrajectory;
use crate::serial_io::IpcToSerial;
use crate::stop_owed::StopCause;

mod dispatch;

mod flush;

use flush::{Drops, flush_to_client, send_event};

use dispatch::dispatch_json_cmd;

const TAPE_BATCH_MAX: usize = 32;
/// Most anchors sent to a client in one pass, so a long replay never holds the loop that reads its commands.
const ANCHOR_BATCH_MAX: usize = 64;

#[derive(Default)]
struct StopWaiters {
    next: u64,
    ids: HashMap<u64, (u64, Instant)>,
}

/// How far a client has been told the raw log's segments: the next segment it has not heard.
#[derive(Default)]
struct AnchorCursor {
    next: u64,
    buf: Vec<RawAnchor>,
}

pub struct IpcChannels {
    /// The crank model the trajectory load is judged on (`CrankIK::first_unreachable`), the one the engine drives.
    pub ik: CrankIK,
    /// The engine's tick rate (Hz): the grid a loaded trajectory is judged on.
    pub rate_hz: f64,
    pub cmd_tx: EventTx<RtCommand>,
    pub traj_tx: Producer<StagedTrajectory>,
    pub traj_recycle_rx: Consumer<StagedTrajectory>,
    pub serial_tx: EventTx<IpcToSerial>,
    pub telem_rx: Consumer<TelemetrySnapshot>,
    pub tape_rx: Consumer<TapeSample>,
    /// The rt thread's count of tape samples its ring had no room for (rt_loop.rs).
    pub tape_dropped: Arc<AtomicU64>,
    /// The rt thread's count of telemetry snapshots its ring had no room for (#1675): stamped onto each HEALTH frame sent.
    pub telem_dropped: Arc<AtomicU64>,
    /// The engine's tube overflow as of the last tick (#1675): stamped onto each HEALTH frame sent.
    pub tube_overflow: Arc<AtomicU64>,
    /// The count of one-shot events the serial thread, the rt thread and the link watch found their ring full for (event_tx.rs, #1458).
    pub events_refused: Arc<AtomicU64>,
    pub ser_event_rx: Consumer<IpcEvent>,
    pub health_rx: Arc<DropOldestRing<HealthEvent>>,
    pub rt_event_rx: Consumer<RtEvent>,
    pub watch_event_rx: Consumer<IpcEvent>,
    /// The anchors of the raw log's segments: every client is told each one, from the first on (#1444).
    pub raw_anchors: Arc<AnchorLog>,
}

/// The stop outcomes no client was connected to hear (`IpcEvent::StopOutcome`, #1303): the next client is told them first. A stop decided
/// as a client leaves (`StopCause::ClientEof`) and the handshake's stop before the first client connects end while no client is there.
/// Bounded: past `HELD_MAX` the oldest goes, and the daemon's log says so. Also the board's latest state (`IpcEvent::BoardState`, #1546), the
/// newest alone, in a place of its own that `HELD_MAX` does not count: a state is a record, a stop outcome is what the host judges a stop by,
/// so the state never takes a stop outcome's place. The first STATUS of a connection is read before the host's client connects, and the
/// host's log starts with the state it found.
#[derive(Default)]
struct Held(VecDeque<IpcEvent>, Option<IpcEvent>);

const HELD_MAX: usize = 64;

impl Held {
    /// Keeps `ev` if it is a stop outcome or the board's state (the newest replaces the one held); any other event is not this host's to keep.
    fn keep(&mut self, ev: IpcEvent) {
        match ev {
            IpcEvent::StopOutcome { .. } => {}
            IpcEvent::BoardState { .. } => {
                if let Some(old) = self.1.replace(ev) {
                    warn(&format!(
                        "sp2-daemon ipc: a board state held for the next client was replaced by a newer one; dropped: {old:?}"
                    ));
                }
                return;
            }
            _ => return,
        }
        if self.0.len() == HELD_MAX
            && let Some(old) = self.0.pop_front()
        {
            warn(&format!(
                "sp2-daemon ipc: {HELD_MAX} stop outcomes held for the next client; dropped the oldest: {old:?}"
            ));
        }
        self.0.push_back(ev);
    }

    /// Tells the client every held outcome, oldest first, then the held state; one its queue refuses stays held, with those after it.
    fn tell(&mut self, out: &mut ClientOut) -> bool {
        while let Some(ev) = self.0.pop_front() {
            if !send_event(out, &ev) {
                self.0.push_front(ev);
                return false;
            }
        }
        if let Some(ev) = self.1.take()
            && !send_event(out, &ev)
        {
            self.1 = Some(ev);
            return false;
        }
        true
    }
}

fn bind_secure_unix(sock_path: &Path) -> io::Result<UnixListener> {
    if let Ok(meta) = fs::symlink_metadata(sock_path) {
        if !meta.file_type().is_socket() {
            return Err(io::Error::new(
                io::ErrorKind::AlreadyExists,
                format!("{} exists and is not a socket", sock_path.display()),
            ));
        }
        match UnixStream::connect(sock_path) {
            Ok(_) => {
                return Err(io::Error::new(
                    io::ErrorKind::AddrInUse,
                    format!(
                        "another sp2-daemon is already listening on {}",
                        sock_path.display()
                    ),
                ));
            }
            Err(e) if e.kind() == io::ErrorKind::ConnectionRefused => {
                fs::remove_file(sock_path)?;
            }
            Err(e) => return Err(e),
        }
    }
    if let Some(parent) = sock_path.parent()
        && !parent.as_os_str().is_empty()
    {
        fs::create_dir_all(parent)?;
    }
    let listener = UnixListener::bind(sock_path)?;
    fs::set_permissions(sock_path, fs::Permissions::from_mode(0o600))?;
    listener.set_nonblocking(true)?;
    Ok(listener)
}

pub fn run_ipc_thread(
    sock_path: &Path,
    mut link: LinkTime,
    shutdown: Arc<AtomicBool>,
    estop: Arc<AtomicU64>,
    mut ch: IpcChannels,
) -> io::Result<()> {
    let listener = bind_secure_unix(sock_path)?;
    let mut held = Held::default();
    let mut stops = StopWaiters::default();

    while !shutdown.load(Ordering::Relaxed) {
        while ch.telem_rx.pop().is_ok() {}
        while ch.tape_rx.pop().is_ok() {}
        while let Ok(ev) = ch.ser_event_rx.pop() {
            held.keep(ev);
        }
        // No client is connected: these events had no receiver, so they are not losses; a client reads current state when it connects.
        while ch.rt_event_rx.pop().is_ok() {}
        while ch.watch_event_rx.pop().is_ok() {}
        while ch.traj_recycle_rx.pop().is_ok() {}

        match listener.accept() {
            Ok((stream, _)) => {
                stops.ids.clear();
                let why = serve_client(
                    stream, &mut link, &shutdown, &estop, &mut ch, &mut held, &mut stops,
                );
                warn(&format!("sp2-daemon ipc: client disconnected: {why}"));
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(5));
            }
            Err(e) => {
                warn(&format!("sp2-daemon ipc accept error: {e}"));
                thread::sleep(Duration::from_millis(20));
            }
        }
    }
    let _ = fs::remove_file(sock_path);
    Ok(())
}

fn poll_readable(stream: &UnixStream, timeout_ms: i32) -> bool {
    let mut pfd = libc::pollfd {
        fd: stream.as_raw_fd(),
        events: libc::POLLIN,
        revents: 0,
    };
    // SAFETY: valid pollfd pointer for 1 fd.
    let rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
    rc > 0 && (pfd.revents & (libc::POLLIN | libc::POLLHUP | libc::POLLERR)) != 0
}

fn poll_writable(stream: &UnixStream, timeout_ms: i32) -> bool {
    let mut pfd = libc::pollfd {
        fd: stream.as_raw_fd(),
        events: libc::POLLOUT,
        revents: 0,
    };
    // SAFETY: valid pollfd pointer for 1 fd.
    let rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
    rc > 0 && (pfd.revents & (libc::POLLOUT | libc::POLLHUP | libc::POLLERR)) != 0
}

/// Serves one client until it ends the session or the daemon shuts down. Returns why it ended, for the log.
/// However the session ends, the estop flag is raised before anything else is done for the client (the brake-and-hold of a
/// gone client must not wait for the up-to-20 ms flush of its last replies): this function is the one place that raises it.
fn serve_client(
    mut stream: UnixStream,
    link: &mut LinkTime,
    shutdown: &AtomicBool,
    estop: &AtomicU64,
    ch: &mut IpcChannels,
    held: &mut Held,
    stops: &mut StopWaiters,
) -> String {
    if let Err(e) = stream.set_nonblocking(true) {
        StopCause::ClientEof.raise_on(estop);
        return format!("its socket could not be set up: {e}");
    }
    let mut reader = FrameReader::new();
    let mut tape_buf = Vec::with_capacity(TAPE_BATCH_MAX * TAPE_SAMPLE_BYTES);
    // A new client starts at the first segment: it hears every anchor, those from before it connected too (#1444).
    let mut anchors = AnchorCursor::default();
    // What the daemon writes to this client goes through its own bounded queue: a client that reads slowly costs the daemon
    // nothing and no other client anything (#1328).
    let mut out = ClientOut::new(OUT_QUEUE_BYTES);
    // The tape the rt thread dropped is told to this client from its own connect on.
    let mut drops = Drops::new(ch);

    let why = 'serve: {
        while !shutdown.load(Ordering::Relaxed) {
            while ch.traj_recycle_rx.pop().is_ok() {}

            let _ = poll_readable(&stream, 2);
            loop {
                match reader.try_read(&mut stream) {
                    Ok(Some((kind, payload))) => {
                        if !handle_client_frame(
                            &mut out,
                            (kind, &payload),
                            link,
                            shutdown,
                            estop,
                            ch,
                            stops,
                        ) {
                            break 'serve ended(&out);
                        }
                    }
                    Ok(None) => break,
                    Err(e) if e.kind() == io::ErrorKind::UnexpectedEof => {
                        break 'serve "the client closed the connection".to_string();
                    }
                    Err(e) => break 'serve format!("reading from the client failed: {e}"),
                }
            }

            if !held.tell(&mut out)
                || !flush_to_client(
                    ch,
                    &mut tape_buf,
                    &mut anchors,
                    &mut drops,
                    &mut out,
                    held,
                    stops,
                )
            {
                break 'serve ended(&out);
            }
            if let Err(e) = out.pump(&mut stream) {
                break 'serve format!("writing to the client failed: {e}");
            }
        }
        "the daemon is shutting down".to_string()
    };
    StopCause::ClientEof.raise_on(estop);
    finish(&mut stream, &mut out);
    match out.telemetry_dropped() {
        0 => why,
        n => format!("{why} ({n} telemetry frames were dropped for it)"),
    }
}

/// The reason a session the daemon ended gives.
fn ended(out: &ClientOut) -> String {
    out.gone()
        .map_or_else(|| "the session ended".to_string(), str::to_string)
}

/// Writes what is still queued, for at most 20 ms: the reply to a command that ends the session goes out before the socket closes.
fn finish(stream: &mut UnixStream, out: &mut ClientOut) {
    let deadline = Instant::now() + Duration::from_millis(20);
    loop {
        if out.pump(stream).is_err() || out.is_empty() {
            return;
        }
        let now = Instant::now();
        if now >= deadline {
            return;
        }
        let rem = ((deadline - now).as_millis() as i32).clamp(1, 10);
        let _ = poll_writable(stream, rem);
    }
}

fn handle_client_frame(
    out: &mut ClientOut,
    (kind, payload): (u8, &[u8]),
    link: &mut LinkTime,
    shutdown: &AtomicBool,
    estop: &AtomicU64,
    ch: &mut IpcChannels,
    stops: &mut StopWaiters,
) -> bool {
    match kind {
        KIND_BIN_POSE => match decode_fast_target(payload) {
            Some((pose, ttl_s)) => {
                let expires_at = link.now() + ttl_s.clamp(0.005, 5.0);
                // A target with no expiry is refused here: the binary path has no reply, so the refusal is counted for the client.
                if !expires_at.is_finite() {
                    ch.events_refused.fetch_add(1, Ordering::Relaxed);
                    return true;
                }
                let _ = ch.cmd_tx.push(RtCommand {
                    ipc_id: None,
                    action: RtAction::Engine(EngineCmd::SetPoseTarget { pose, expires_at }),
                });
                true
            }
            None => send_event(
                out,
                &IpcEvent::Reply {
                    id: 0,
                    ok: false,
                    text: "invalid binary pose target".to_string(),
                },
            ),
        },
        KIND_JSON_CMD => match serde_json::from_slice::<IpcCommand>(payload) {
            Ok(cmd) => dispatch_json_cmd(out, cmd, shutdown, estop, ch, stops),
            Err(e) => send_event(
                out,
                &IpcEvent::Reply {
                    id: 0,
                    ok: false,
                    text: format!("invalid JSON command: {e}"),
                },
            ),
        },
        other => {
            out.end(format!("it sent an unknown IPC frame kind 0x{other:02x}"));
            let _ = send_event(
                out,
                &IpcEvent::Reply {
                    id: 0,
                    ok: false,
                    text: format!("unknown IPC frame kind 0x{other:02x}"),
                },
            );
            false
        }
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;
    use rtrb::RingBuffer;
    use sp2_core::engine::TiltRegion;

    /// IpcChannels whose far ends nobody holds: every ring is empty and stays so; only the two drop counters are the test's to move.
    pub(super) fn quiet_channels() -> IpcChannels {
        let events_refused = Arc::new(AtomicU64::new(0));
        IpcChannels {
            ik: crate::rig::symmetric_ik(),
            rate_hz: 800.0,
            cmd_tx: EventTx::new(RingBuffer::new(1).0, Arc::clone(&events_refused)),
            traj_tx: RingBuffer::new(1).0,
            traj_recycle_rx: RingBuffer::new(1).1,
            serial_tx: EventTx::new(RingBuffer::new(1).0, Arc::clone(&events_refused)),
            telem_rx: RingBuffer::new(1).1,
            tape_rx: RingBuffer::new(1).1,
            tape_dropped: Arc::new(AtomicU64::new(0)),
            telem_dropped: Arc::new(AtomicU64::new(0)),
            tube_overflow: Arc::new(AtomicU64::new(0)),
            events_refused: Arc::clone(&events_refused),
            ser_event_rx: RingBuffer::new(1).1,
            health_rx: Arc::new(DropOldestRing::new(1, Arc::clone(&events_refused))),
            rt_event_rx: RingBuffer::new(1).1,
            watch_event_rx: RingBuffer::new(1).1,
            raw_anchors: Arc::new(AnchorLog::default()),
        }
    }

    use crate::link_clock::{LinkClock, monotonic_s};

    /// A link clock file as the host writes it: the segment [version, link0, wall0, scale], then the progress and the capacity
    /// (all zero: no progress record yet), 12 float64s in native order.
    fn clock_file(name: &str, segment: [f64; 4]) -> std::path::PathBuf {
        let path = std::env::temp_dir().join(format!("sp2-ipc-ttl-{}-{name}", std::process::id()));
        let bytes: Vec<u8> = segment
            .iter()
            .copied()
            .chain([0.0; 8])
            .flat_map(f64::to_ne_bytes)
            .collect();
        fs::write(&path, bytes).unwrap();
        path
    }

    /// A binary target: six float64s, then the TTL, little endian (`decode_fast_target`).
    fn target_payload(value: f64, ttl_s: f64) -> Vec<u8> {
        let mut p: Vec<u8> = [value; 6]
            .iter()
            .copied()
            .flat_map(f64::to_le_bytes)
            .collect();
        p.extend(ttl_s.to_le_bytes());
        p
    }

    /// #1309: a binary target's TTL counts link seconds, the clock the engine's `link_t` runs on. The link clock reads 1 s at the
    /// start and runs at a quarter of the wall clock, and the wall clock reads about 0 s. The expiry is the link clock's reading
    /// plus the TTL, not the wall clock's plus the TTL.
    /// #1303: between clients only stop outcomes are kept, and the next client is told them first, oldest first; past HELD_MAX the
    /// oldest goes.
    #[test]
    fn stop_outcomes_no_client_heard_are_told_to_the_next_one_in_order() {
        let stop = |n: usize| IpcEvent::StopOutcome {
            cause: "client_eof".to_string(),
            ok: true,
            refused: false,
            text: n.to_string(),
            token: None,
        };
        let mut held = Held::default();
        held.keep(IpcEvent::LinkState {
            up: true,
            reason: "connected".to_string(),
            lost: false,
        });
        for n in 0..HELD_MAX + 2 {
            held.keep(stop(n));
        }
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        assert!(held.tell(&mut out));
        assert!(held.0.is_empty());
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let mut bytes = wire.as_slice();
        let mut reader = FrameReader::new();
        let mut texts = Vec::new();
        while let Ok(Some((_, payload))) = reader.try_read(&mut bytes) {
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            assert_eq!(ev["event"], "stop_outcome");
            texts.push(ev["text"].as_str().unwrap().to_string());
        }
        let want: Vec<String> = (2..HELD_MAX + 2).map(|n| n.to_string()).collect();
        assert_eq!(texts, want);
    }

    /// #1546: the board's state no client heard is told to the next one, the newest alone, after the stop outcomes held before it.
    #[test]
    fn the_newest_board_state_no_client_heard_is_told_to_the_next_one() {
        let state = |s: &str| IpcEvent::BoardState {
            state: s.to_string(),
            drives: vec!["off".to_string(); 6],
            fault: None,
        };
        let mut held = Held::default();
        held.keep(state("off"));
        held.keep(state("on"));
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        assert!(held.tell(&mut out));
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let mut bytes = wire.as_slice();
        let mut reader = FrameReader::new();
        let mut told = Vec::new();
        while let Ok(Some((_, payload))) = reader.try_read(&mut bytes) {
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            told.push((
                ev["event"].as_str().unwrap().to_string(),
                ev["state"].as_str().unwrap().to_string(),
            ));
        }
        assert_eq!(told, vec![("board_state".to_string(), "on".to_string())]);
    }

    /// #1546 (fw-safety review): a board state held beside a full queue of stop outcomes takes none of their places: all HELD_MAX are told, the
    /// oldest among them first, then the state.
    #[test]
    fn a_held_board_state_never_takes_the_place_of_a_stop_outcome() {
        let mut held = Held::default();
        for n in 0..HELD_MAX {
            held.keep(IpcEvent::StopOutcome {
                cause: "client_eof".to_string(),
                ok: true,
                refused: false,
                text: n.to_string(),
                token: None,
            });
        }
        for state in ["off", "enabling", "on"] {
            held.keep(IpcEvent::BoardState {
                state: state.to_string(),
                drives: vec!["on".to_string(); 6],
                fault: None,
            });
        }
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        assert!(held.tell(&mut out));
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let mut bytes = wire.as_slice();
        let mut reader = FrameReader::new();
        let mut told = Vec::new();
        while let Ok(Some((_, payload))) = reader.try_read(&mut bytes) {
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            let text = ev["text"].as_str().or(ev["state"].as_str()).unwrap();
            told.push(format!("{}:{text}", ev["event"].as_str().unwrap()));
        }
        let mut want: Vec<String> = (0..HELD_MAX).map(|n| format!("stop_outcome:{n}")).collect();
        want.push("board_state:on".to_string());
        assert_eq!(told, want);
    }

    #[test]
    fn binary_targets_expire_on_the_link_clock() {
        let path = clock_file("scale-quarter", [1.0, 0.0, monotonic_s() - 4.0, 0.25]);
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
        let (cmd_tx, mut cmd_rx) = RingBuffer::<RtCommand>::new(8);
        let mut ch = quiet_channels();
        ch.cmd_tx = EventTx::new(cmd_tx, Arc::clone(&ch.events_refused));
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let (shutdown, estop) = (AtomicBool::new(false), AtomicU64::new(0));
        let ttl = 1.0;
        let payload = target_payload(0.0, ttl);
        let before = link.now();
        assert!(handle_client_frame(
            &mut out,
            (KIND_BIN_POSE, &payload),
            &mut link,
            &shutdown,
            &estop,
            &mut ch,
            &mut StopWaiters::default(),
        ));
        let after = link.now();
        // A command that is not a target reads as NaN, which fails the range check below.
        let expires_at = match cmd_rx.pop().unwrap().action {
            RtAction::Engine(EngineCmd::SetPoseTarget { expires_at, .. }) => expires_at,
            _ => f64::NAN,
        };
        assert!(
            (before + ttl..=after + ttl).contains(&expires_at),
            "the expiry {expires_at} is not the link clock {before}..{after} plus the TTL {ttl}"
        );
        fs::remove_file(&path).unwrap();
    }

    #[test]
    fn a_binary_target_whose_link_clock_is_unreadable_is_counted_for_the_client() {
        let path = clock_file("unreadable", [1.0, 0.0, monotonic_s(), 1.0]);
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
        fs::write(&path, []).unwrap();
        let (cmd_tx, mut cmd_rx) = RingBuffer::<RtCommand>::new(8);
        let mut ch = quiet_channels();
        ch.cmd_tx = EventTx::new(cmd_tx, Arc::clone(&ch.events_refused));
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let (shutdown, estop) = (AtomicBool::new(false), AtomicU64::new(0));
        let payload = target_payload(0.0, 1.0);
        assert!(handle_client_frame(
            &mut out,
            (KIND_BIN_POSE, &payload),
            &mut link,
            &shutdown,
            &estop,
            &mut ch,
            &mut StopWaiters::default(),
        ));
        assert!(
            cmd_rx.pop().is_err(),
            "a target with no expiry must not reach the engine"
        );
        assert_eq!(
            ch.events_refused.load(Ordering::Relaxed),
            1,
            "a target refused for an unreadable link clock is counted, not dropped silently"
        );
        fs::remove_file(&path).unwrap();
    }

    /// The cone a stream is certified for reaches the engine ahead of the stream's targets, on their own ring; a motion that names none says so too.
    /// What is no cone is refused and nothing is asked of the board.
    #[test]
    fn resume_motion_tells_the_engine_the_cone_before_it_asks_the_board() {
        let mut link = LinkTime::new(Instant::now(), None);
        let (cmd_tx, mut cmd_rx) = RingBuffer::<RtCommand>::new(8);
        let (serial_tx, mut serial_rx) = RingBuffer::<IpcToSerial>::new(8);
        let mut ch = quiet_channels();
        ch.cmd_tx = EventTx::new(cmd_tx, Arc::clone(&ch.events_refused));
        ch.serial_tx = EventTx::new(serial_tx, Arc::clone(&ch.events_refused));
        let (shutdown, estop) = (AtomicBool::new(false), AtomicU64::new(0));
        let mut said = |ch: &mut IpcChannels, cone: &str| {
            let json = format!(r#"{{"cmd":"resume_motion","id":7{cone}}}"#);
            assert!(handle_client_frame(
                &mut ClientOut::new(OUT_QUEUE_BYTES),
                (KIND_JSON_CMD, json.as_bytes()),
                &mut link,
                &shutdown,
                &estop,
                ch,
                &mut StopWaiters::default(),
            ));
        };
        let cone = r#","cone":{"home":[0,0,32.5],"pivot":[0,0,94.925],"cap_deg":21.2}"#;
        let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 21.2);
        assert!(region.is_some());
        for (cone, want) in [(cone, region), ("", None)] {
            said(&mut ch, cone);
            let told = cmd_rx.pop().unwrap().action;
            assert!(
                matches!(told, RtAction::Engine(EngineCmd::StreamRegion(got)) if got == want),
                "the engine was told {told:?}, not {want:?}"
            );
            assert!(matches!(
                serial_rx.pop(),
                Ok(IpcToSerial::ResumeMotion { ipc_id: 7 })
            ));
        }
        said(
            &mut ch,
            r#","cone":{"home":[0,0,32.5],"pivot":[0,0,94.925],"cap_deg":90}"#,
        );
        assert!(cmd_rx.pop().is_err() && serial_rx.pop().is_err());
    }

    #[test]
    fn a_fast_target_the_command_ring_refuses_is_counted_for_the_client() {
        let path = clock_file("refused-target", [1.0, 0.0, monotonic_s(), 1.0]);
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
        let (mut cmd_tx, _cmd_rx) = RingBuffer::<RtCommand>::new(1);
        cmd_tx
            .push(RtCommand {
                ipc_id: None,
                action: RtAction::Engine(EngineCmd::Hold),
            })
            .unwrap();
        let mut ch = quiet_channels();
        ch.cmd_tx = EventTx::new(cmd_tx, Arc::clone(&ch.events_refused));
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let (shutdown, estop) = (AtomicBool::new(false), AtomicU64::new(0));
        let payload = target_payload(0.0, 1.0);
        assert!(handle_client_frame(
            &mut out,
            (KIND_BIN_POSE, &payload),
            &mut link,
            &shutdown,
            &estop,
            &mut ch,
            &mut StopWaiters::default(),
        ));
        assert_eq!(
            ch.events_refused.load(Ordering::Relaxed),
            1,
            "a target the full command ring refused is counted, not lost silently"
        );
        fs::remove_file(&path).unwrap();
    }
}
