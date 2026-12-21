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
use sp2_core::wire::PowerAction;

use crate::client_out::{ClientOut, OUT_QUEUE_BYTES};
use crate::diag::warn;
use crate::event_tx::EventTx;
use crate::health_ring::DropOldestRing;
use crate::link_clock::LinkTime;
use crate::protocol::*;
use crate::rawlog::{AnchorLog, RawAnchor};
use crate::rt_loop::StagedTrajectory;
use crate::serial_io::IpcToSerial;
use crate::stop_owed::{StopCause, StopSignal};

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
        let mut pfd = libc::pollfd {
            fd: stream.as_raw_fd(),
            events: libc::POLLOUT,
            revents: 0,
        };
        let rem = ((deadline - now).as_millis() as i32).clamp(1, 10);
        // SAFETY: valid pollfd pointer for 1 fd.
        let _ = unsafe { libc::poll(&mut pfd, 1, rem) };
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

fn push_rt_cmd(out: &mut ClientOut, id: u64, cmd: EngineCmd, ch: &mut IpcChannels) -> bool {
    push_rt_action(out, id, RtAction::Engine(cmd), ch)
}

fn push_rt_action(out: &mut ClientOut, id: u64, action: RtAction, ch: &mut IpcChannels) -> bool {
    if ch
        .cmd_tx
        .push(RtCommand {
            ipc_id: Some(id),
            action,
        })
        .is_err()
    {
        return send_event(
            out,
            &IpcEvent::Reply {
                id,
                ok: false,
                text: "cmd queue full".to_string(),
            },
        );
    }
    true
}

fn dispatch_json_cmd(
    out: &mut ClientOut,
    cmd: IpcCommand,
    shutdown: &AtomicBool,
    estop: &AtomicU64,
    ch: &mut IpcChannels,
    stops: &mut StopWaiters,
) -> bool {
    match cmd {
        IpcCommand::Ping { id } => send_event(
            out,
            &IpcEvent::Reply {
                id,
                ok: true,
                text: format!("pong {PROTOCOL}"),
            },
        ),
        IpcCommand::Stop { id } => {
            StopCause::Operator.raise_on(estop);
            push_rt_cmd(out, id, EngineCmd::Stop, ch)
        }
        IpcCommand::StopConfirm { id } => {
            // A busy latch still represents an urgent stop, but its eventual result is not this request's.
            stops
                .ids
                .retain(|_, (_, started)| started.elapsed() < Duration::from_secs(30));
            if stops.ids.len() >= 256 || stops.next >= StopSignal::MAX_TOKEN {
                StopCause::Operator.raise_on(estop);
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: "stop sent; outcome unavailable".to_string(),
                    },
                );
            }
            stops.next += 1;
            let signal = StopSignal {
                cause: StopCause::Operator,
                token: stops.next,
            };
            if !signal.raise_on(estop) {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: "stop coalesced; its outcome is unconfirmed".to_string(),
                    },
                );
            }
            stops.ids.insert(signal.token, (id, Instant::now()));
            let _ = ch.cmd_tx.push(RtCommand {
                ipc_id: None,
                action: RtAction::Engine(EngineCmd::Stop),
            });
            true
        }
        IpcCommand::Hold { id } => push_rt_cmd(out, id, EngineCmd::Hold, ch),
        IpcCommand::Power { id, action, leg } => match PowerAction::parse(&action) {
            Ok(act) => {
                // On Power(stop), freeze engine trim/hold without triggering a second duplicate
                // PowerStop frame from rt-tick; the single POWER(stop) goes via ipc_rx -> G474.
                if act == PowerAction::Stop {
                    let _ = ch.cmd_tx.push(RtCommand {
                        ipc_id: None,
                        action: RtAction::Engine(EngineCmd::Stop),
                    });
                }
                forward_serial(
                    out,
                    id,
                    IpcToSerial::Power {
                        ipc_id: id,
                        action: act,
                        leg,
                    },
                    ch,
                )
            }
            Err(e) => send_event(
                out,
                &IpcEvent::Reply {
                    id,
                    ok: false,
                    text: e.0,
                },
            ),
        },
        IpcCommand::Origin { id, turns } => {
            forward_serial(out, id, IpcToSerial::Origin { ipc_id: id, turns }, ch)
        }
        IpcCommand::Config { id, cfg } => {
            forward_serial(out, id, IpcToSerial::Config { ipc_id: id, cfg }, ch)
        }
        IpcCommand::Adopt { id, cfg } => {
            forward_serial(out, id, IpcToSerial::Adopt { ipc_id: id, cfg }, ch)
        }
        IpcCommand::Adoptable { id, crcs } => {
            forward_serial(out, id, IpcToSerial::Adoptable { ipc_id: id, crcs }, ch)
        }
        IpcCommand::QRef { id, q_ref } => {
            forward_serial(out, id, IpcToSerial::QRef { ipc_id: id, q_ref }, ch)
        }
        IpcCommand::ResumeMotion { id } => {
            forward_serial(out, id, IpcToSerial::ResumeMotion { ipc_id: id }, ch)
        }
        IpcCommand::Diag { id, wait_s } => {
            forward_serial(out, id, IpcToSerial::Diag { ipc_id: id, wait_s }, ch)
        }
        IpcCommand::Fan { id, level } => {
            forward_serial(out, id, IpcToSerial::Fan { ipc_id: id, level }, ch)
        }
        IpcCommand::Light { id, level } => {
            forward_serial(out, id, IpcToSerial::Light { ipc_id: id, level }, ch)
        }
        IpcCommand::Mpwr { id, level } => {
            forward_serial(out, id, IpcToSerial::Mpwr { ipc_id: id, level }, ch)
        }
        IpcCommand::Aux { id, text } => {
            forward_serial(out, id, IpcToSerial::Aux { ipc_id: id, text }, ch)
        }
        IpcCommand::LoadTrajectory {
            id,
            traj_id,
            dt,
            poses,
            recovery,
        } => {
            let staged = StagedTrajectory::new(id, traj_id, dt, poses, recovery);
            if let Some(sample) = ch.ik.first_unreachable(staged.poses()) {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: format!("trajectory sample {sample} is unreachable"),
                    },
                );
            }
            if let Some((t, near)) = staged.first_unreachable_tick(&ch.ik, ch.rate_hz) {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: format!("trajectory is unreachable at {t:.3} s (near sample {near})"),
                    },
                );
            }
            if ch.traj_tx.push(staged).is_err() {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: "trajectory queue full".to_string(),
                    },
                );
            }
            true
        }
        IpcCommand::StartTrajectory { id } => push_rt_cmd(
            out,
            id,
            // (the start time is the RT loop's to set: the tick's own time, which is the clock the trajectory is evaluated on)
            EngineCmd::StartTrajectory { start_t: 0.0 },
            ch,
        ),
        IpcCommand::StartRecovery {
            id,
            traj_id,
            expires_at,
        } => push_rt_action(
            out,
            id,
            RtAction::StartRecovery {
                traj_id,
                expires_at,
            },
            ch,
        ),
        IpcCommand::RenewRecovery {
            id,
            traj_id,
            expires_at,
        } => push_rt_action(
            out,
            id,
            RtAction::RenewRecovery {
                traj_id,
                expires_at,
            },
            ch,
        ),
        IpcCommand::SetCalZero { id, cal } => push_rt_cmd(out, id, EngineCmd::SetCalZero(cal), ch),
        IpcCommand::Shutdown { id } => {
            out.end("it asked the daemon to shut down".to_string());
            let _ = send_event(
                out,
                &IpcEvent::Reply {
                    id,
                    ok: true,
                    text: "shutting down".to_string(),
                },
            );
            StopCause::ClientEof.raise_on(estop);
            shutdown.store(true, Ordering::Release);
            false
        }
    }
}

fn forward_serial(out: &mut ClientOut, id: u64, rpc: IpcToSerial, ch: &mut IpcChannels) -> bool {
    if ch.serial_tx.push(rpc).is_err() {
        return send_event(
            out,
            &IpcEvent::Reply {
                id,
                ok: false,
                text: "serial RPC queue full".to_string(),
            },
        );
    }
    true
}

/// Tells the client the anchors of the segments it has not heard, at most [`ANCHOR_BATCH_MAX`] a pass.
fn send_anchors(out: &mut ClientOut, ch: &IpcChannels, cursor: &mut AnchorCursor) -> bool {
    ch.raw_anchors.since(cursor.next, &mut cursor.buf);
    for a in cursor.buf.iter().take(ANCHOR_BATCH_MAX) {
        if !send_event(out, &anchor_event(a)) {
            return false;
        }
        cursor.next = a.segment + 1;
    }
    true
}

/// The event of an anchor. A link time or scale the clock could not read is null (non-finite numbers serialize as null).
fn anchor_event(a: &RawAnchor) -> IpcEvent {
    let finite = |x: f64| x.is_finite().then_some(x);
    IpcEvent::RawSegment {
        segment: a.segment,
        t: finite(a.t),
        wall: a.wall,
        mono: a.mono,
        scale: finite(a.scale),
    }
}

/// How much tape the rt thread dropped since a client connected, and how much of that the client was told.
/// What this client is told it lost to a full ring: the tape samples and the one-shot events.
struct Drops {
    tape: DropReport,
    events: DropReport,
}

impl Drops {
    fn new(ch: &IpcChannels) -> Self {
        Self {
            tape: DropReport::new(ch.tape_dropped.load(Ordering::Relaxed)),
            events: DropReport::new(ch.events_refused.load(Ordering::Relaxed)),
        }
    }
}

struct DropReport {
    base: u64,
    reported: u64,
    last_report: Option<Instant>,
}

impl DropReport {
    fn new(total_at_connect: u64) -> Self {
        Self {
            base: total_at_connect,
            reported: 0,
            last_report: None,
        }
    }

    /// The running total since connect, when it grew since the last report and the last report is a second old.
    fn due(&mut self, total: u64, now: Instant) -> Option<u64> {
        let dropped = total.saturating_sub(self.base);
        let old_enough = self
            .last_report
            .is_none_or(|t| now.duration_since(t) >= Duration::from_secs(1));
        if dropped <= self.reported || !old_enough {
            return None;
        }
        self.reported = dropped;
        self.last_report = Some(now);
        Some(dropped)
    }
}

/// Moves what the daemon has for this client into its queue. False: something that must not be lost did not fit; the session ends
/// (`out.gone()` says why). Only telemetry and the tape are ever dropped for a slow client, and both are counted and told to it
/// (`TelemetryDropped`, `TapeDropped`); an event the daemon's own threads found their ring full for is counted and told too
/// (`EventsDropped`).
fn flush_to_client(
    ch: &mut IpcChannels,
    tape_buf: &mut Vec<u8>,
    anchors: &mut AnchorCursor,
    drops: &mut Drops,
    out: &mut ClientOut,
    held: &mut Held,
    stops: &mut StopWaiters,
) -> bool {
    if !send_anchors(out, ch, anchors) {
        return false;
    }
    while let Ok(ev) = ch.ser_event_rx.pop() {
        let answer = match &ev {
            IpcEvent::StopOutcome {
                token: Some(token),
                ok,
                text,
                ..
            } => stops.ids.remove(token).map(|(id, _)| IpcEvent::Reply {
                id,
                ok: *ok,
                text: text.clone(),
            }),
            _ => None,
        };
        if !send_event(out, &ev) {
            // A stop's outcome this client could not take is the next client's (`Held`).
            held.keep(ev);
            return false;
        }
        if let Some(answer) = answer
            && !send_event(out, &answer)
        {
            return false;
        }
    }
    // HEALTH is state, not a record: while the queue has no room a frame stays in its ring, which drops its own oldest (DropOldestRing).
    // Sent with its receipt (protocol.rs `rx_s`): a frame the ring held while the client was away reads as old as its wait (#1420).
    while out.has_room() {
        let Some(ev) = ch.health_rx.pop() else { break };
        // The daemon's own drop counts ride each HEALTH frame (#1675): stamped at sending, so the host reads the totals as of
        // this frame, not as of its receipt.
        let ev = ev.stamped(
            ch.telem_dropped.load(Ordering::Relaxed),
            ch.tube_overflow.load(Ordering::Relaxed),
        );
        if !send_event(out, &IpcEvent::Health(Box::new(ev))) {
            return false;
        }
    }
    while let Ok(ev) = ch.rt_event_rx.pop() {
        if !send_event(out, &ev.into_ipc()) {
            return false;
        }
    }
    while let Ok(ev) = ch.watch_event_rx.pop() {
        if !send_event(out, &ev) {
            return false;
        }
    }
    let mut newest = None;
    while let Ok(snap) = ch.telem_rx.pop() {
        newest = Some(snap);
    }
    if let Some(snap) = newest {
        out.push_telemetry(&snap.to_bytes());
    }
    if let Some(dropped) = out.take_drop_report(Instant::now())
        && !send_event(out, &IpcEvent::TelemetryDropped { dropped })
    {
        return false;
    }
    if out.has_room()
        && let Some(dropped) = drops
            .tape
            .due(ch.tape_dropped.load(Ordering::Relaxed), Instant::now())
        && !send_event(out, &IpcEvent::TapeDropped { dropped })
    {
        return false;
    }
    if out.has_room()
        && let Some(dropped) = drops
            .events
            .due(ch.events_refused.load(Ordering::Relaxed), Instant::now())
        && !send_event(out, &IpcEvent::EventsDropped { dropped })
    {
        return false;
    }
    // The tape is recorded data, not telemetry: it stays in its ring until the queue has room for it. A ring that fills meanwhile (a
    // client stalled past 2.56 s) drops its newest samples; the rt thread counts them, and `TapeDropped` says how many.
    if out.has_room() {
        tape_buf.clear();
        let mut n = 0;
        while n < TAPE_BATCH_MAX {
            match ch.tape_rx.pop() {
                Ok(sample) => {
                    sample.encode_into(tape_buf);
                    n += 1;
                }
                Err(_) => break,
            }
        }
        if !tape_buf.is_empty() && !out.push(KIND_BIN_TAPE, tape_buf) {
            return false;
        }
    }
    true
}

fn send_event(out: &mut ClientOut, ev: &IpcEvent) -> bool {
    match serde_json::to_vec(ev) {
        Ok(bytes) => out.push(KIND_JSON_EVENT, &bytes),
        Err(e) => {
            out.end(format!("an event could not be encoded: {e}"));
            false
        }
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;
    use rtrb::RingBuffer;

    #[test]
    fn confirmed_stop_coalescing_never_answers_a_different_request() {
        let mut ch = quiet_channels();
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        let mut stops = StopWaiters::default();
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 11 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        let first = StopSignal::from_word(estop.load(Ordering::Acquire)).unwrap();
        assert_eq!(stops.ids.get(&first.token).map(|(id, _)| *id), Some(11));
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 12 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        assert_eq!(
            StopSignal::from_word(estop.swap(0, Ordering::AcqRel)),
            Some(first)
        );
        assert_eq!(stops.ids.len(), 1);

        let mut bytes = Vec::new();
        out.pump(&mut bytes).unwrap();
        let mut reader = FrameReader::new();
        let (_, payload) = reader.try_read(&mut bytes.as_slice()).unwrap().unwrap();
        let reply: serde_json::Value = serde_json::from_slice(&payload).unwrap();
        assert_eq!(reply["id"], 12);
        assert_eq!(reply["ok"], false);
        assert!(reply["text"].as_str().unwrap().contains("unconfirmed"));
    }

    #[test]
    fn full_confirmation_table_does_not_prevent_an_urgent_stop() {
        let mut ch = quiet_channels();
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        let mut stops = StopWaiters::default();
        for token in 1..=256 {
            stops.ids.insert(token, (token, Instant::now()));
        }
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 300 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops,
        ));
        assert_eq!(
            StopSignal::from_word(estop.swap(0, Ordering::AcqRel)),
            Some(StopSignal {
                cause: StopCause::Operator,
                token: 0
            })
        );
    }

    #[test]
    fn old_session_stop_outcome_cannot_answer_reused_ipc_id() {
        let mut ch = quiet_channels();
        let (mut tx, rx) = RingBuffer::new(4);
        ch.ser_event_rx = rx;
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let mut stops = StopWaiters::default();
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 1 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        let old = StopSignal::from_word(estop.swap(0, Ordering::AcqRel)).unwrap();
        stops.ids.clear(); // a new IPC session, whose request ids may start at one again
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 1 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        let new = StopSignal::from_word(estop.swap(0, Ordering::AcqRel)).unwrap();
        assert_ne!(old.token, new.token);
        tx.push(crate::stop_owed::signal_answered(old, false, "old refusal"))
            .unwrap();
        let mut tape = Vec::new();
        let mut anchors = AnchorCursor::default();
        let mut drops = Drops::new(&ch);
        assert!(flush_to_client(
            &mut ch,
            &mut tape,
            &mut anchors,
            &mut drops,
            &mut out,
            &mut Held::default(),
            &mut stops
        ));
        assert_eq!(stops.ids.get(&new.token).map(|(id, _)| *id), Some(1));
        let mut bytes = Vec::new();
        out.pump(&mut bytes).unwrap();
        let mut reader = FrameReader::new();
        let mut input = bytes.as_slice();
        let mut events = Vec::new();
        while let Ok(Some((_, payload))) = reader.try_read(&mut input) {
            events.push(serde_json::from_slice::<serde_json::Value>(&payload).unwrap());
        }
        assert!(events.iter().all(|event| event["event"] != "reply"));

        tx.push(crate::stop_owed::signal_answered(new, true, "new accepted"))
            .unwrap();
        assert!(flush_to_client(
            &mut ch,
            &mut tape,
            &mut anchors,
            &mut drops,
            &mut out,
            &mut Held::default(),
            &mut stops,
        ));
        assert!(stops.ids.is_empty());
        let mut bytes = Vec::new();
        out.pump(&mut bytes).unwrap();
        let mut input = bytes.as_slice();
        let mut events = Vec::new();
        while let Ok(Some((_, payload))) = reader.try_read(&mut input) {
            events.push(serde_json::from_slice::<serde_json::Value>(&payload).unwrap());
        }
        assert!(
            events
                .iter()
                .any(|event| event["event"] == "reply" && event["id"] == 1 && event["ok"] == true)
        );
    }

    /// IpcChannels whose far ends nobody holds: every ring is empty and stays so; only the two drop counters are the test's to move.
    fn quiet_channels() -> IpcChannels {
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

    /// A trajectory whose spline leaves reach between reachable samples is refused with its time, and nothing is staged for the RT loop.
    #[test]
    fn a_trajectory_that_leaves_reach_between_its_samples_is_refused_and_nothing_is_staged() {
        let mut ch = quiet_channels();
        let (traj_tx, mut traj_rx) = RingBuffer::new(1);
        ch.traj_tx = traj_tx;
        let at = |z: f64| [0.0, 0.0, z, 0.0, 0.0, 0.0];
        let mut z_edge = 0.0;
        while ch.ik.first_unreachable(&[at(z_edge + 0.5)]).is_none() {
            z_edge += 0.5;
            assert!(z_edge < 1000.0, "the rig never leaves reach");
        }
        let rest = [0.0; sp2_core::LEGS];
        let poses = vec![rest, rest, at(z_edge), at(z_edge), at(z_edge), rest, rest];
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        let mut stops = StopWaiters::default();
        let _ = dispatch_json_cmd(
            &mut out,
            IpcCommand::LoadTrajectory {
                id: 7,
                traj_id: 3,
                dt: 0.02,
                poses,
                recovery: false,
            },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops,
        );
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let wire = String::from_utf8_lossy(&wire);
        assert!(wire.contains("\"ok\":false"), "{wire}");
        assert!(wire.contains("trajectory is unreachable at"), "{wire}");
        assert!(traj_rx.pop().is_err(), "a refused trajectory is not staged");
    }

    /// One pass of `flush_to_client` and its write to the client: what reached it, as (event name, dropped) pairs for
    /// the two drop reports.
    fn flush_once(
        ch: &mut IpcChannels,
        drops: &mut Drops,
        out: &mut ClientOut,
    ) -> Vec<(String, u64)> {
        let mut tape_buf = Vec::new();
        let mut anchors = AnchorCursor::default();
        assert!(flush_to_client(
            ch,
            &mut tape_buf,
            &mut anchors,
            drops,
            out,
            &mut Held::default(),
            &mut StopWaiters::default(),
        ));
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let mut got = Vec::new();
        let mut bytes = wire.as_slice();
        let mut reader = FrameReader::new();
        while let Ok(Some((kind, payload))) = reader.try_read(&mut bytes) {
            if kind != KIND_JSON_EVENT {
                continue;
            }
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            if let Some(name) = ev["event"].as_str().filter(|n| n.ends_with("_dropped")) {
                got.push((name.to_string(), ev["dropped"].as_u64().unwrap()));
            }
        }
        got
    }

    /// Fills the client's queue until it has no room.
    fn fill(out: &mut ClientOut) {
        let filler = format!(r#"{{"event":"filler","pad":"{}"}}"#, " ".repeat(4096));
        let filler = filler.as_bytes();
        while out.has_room() {
            assert!(out.push(KIND_JSON_EVENT, filler));
        }
    }

    #[test]
    fn a_rising_count_of_refused_events_is_told_to_the_client_as_a_running_total_since_it_connected()
     {
        let mut ch = quiet_channels();
        ch.events_refused.store(5, Ordering::Relaxed);
        let mut drops = Drops::new(&ch);
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        assert_eq!(
            flush_once(&mut ch, &mut drops, &mut out),
            vec![],
            "nothing was refused since this client connected: the 5 before it are not its gap"
        );
        ch.events_refused.store(8, Ordering::Relaxed);
        ch.tape_dropped.store(40, Ordering::Relaxed);
        assert_eq!(
            flush_once(&mut ch, &mut drops, &mut out),
            vec![
                ("tape_dropped".to_string(), 40),
                ("events_dropped".to_string(), 3)
            ],
            "both counts are told, each with its own total"
        );
    }

    fn health_msg() -> sp2_core::wire::HealthMsg {
        sp2_core::wire::HealthMsg {
            seq: 7,
            f5_deferred: 0,
            f5_clipped: 0,
            stray: 0,
            bad_crc: 0,
            tx_refused: 0,
            tec: [0; sp2_core::wire::BUSES],
            rec: [0; sp2_core::wire::BUSES],
            asks: [0; sp2_core::LEGS],
            misses: [0; sp2_core::LEGS],
            skips: [0; sp2_core::LEGS],
            slips: [0; sp2_core::LEGS],
            giveups: [0; sp2_core::LEGS],
            reset: None,
            up_ms: None,
            turns: None,
            turns_crc: None,
            aux: None,
            fan: None,
            mpwr: None,
            ambiguous: None,
            down: None,
            quiet: None,
            tgt: None,
        }
    }

    /// Each HEALTH frame sent carries the daemon's drop counts as of sending (#1675): stamped by `flush_to_client`, not the
    /// zeros `HealthEvent::of` left in them.
    #[test]
    fn a_health_frame_sent_carries_the_daemons_drop_counts() {
        let mut ch = quiet_channels();
        ch.telem_dropped.store(3, Ordering::Relaxed);
        ch.tube_overflow.store(5, Ordering::Relaxed);
        ch.health_rx.push(HealthEvent::of(&health_msg(), 2.0, 1.0));
        let mut drops = Drops::new(&ch);
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let mut tape_buf = Vec::new();
        let mut anchors = AnchorCursor::default();
        assert!(flush_to_client(
            &mut ch,
            &mut tape_buf,
            &mut anchors,
            &mut drops,
            &mut out,
            &mut Held::default(),
            &mut StopWaiters::default(),
        ));
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let mut bytes = wire.as_slice();
        let mut reader = FrameReader::new();
        let mut health = None;
        while let Ok(Some((kind, payload))) = reader.try_read(&mut bytes) {
            if kind == KIND_JSON_EVENT {
                let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
                if ev["event"] == "health" {
                    health = Some(ev);
                }
            }
        }
        let health = health.expect("the health frame was sent");
        assert_eq!(
            health["telem_dropped"], 3,
            "the telemetry refusals ride the frame"
        );
        assert_eq!(
            health["tube_overflow"], 5,
            "the tube overflow rides the frame"
        );
    }

    #[test]
    fn a_count_that_rises_while_the_queue_has_no_room_is_told_when_room_returns() {
        let mut ch = quiet_channels();
        let mut drops = Drops::new(&ch);
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        fill(&mut out);
        ch.events_refused.store(2, Ordering::Relaxed);
        let first = flush_once(&mut ch, &mut drops, &mut out);
        assert!(
            first.iter().all(|(name, _)| name != "events_dropped"),
            "no room: the report waits, it does not end the session or disappear ({first:?})"
        );
        ch.events_refused.store(6, Ordering::Relaxed);
        let mut told = None;
        for _ in 0..3 {
            let got = flush_once(&mut ch, &mut drops, &mut out);
            if let Some((_, n)) = got.into_iter().find(|(name, _)| name == "events_dropped") {
                told = Some(n);
            }
        }
        assert_eq!(
            told,
            Some(6),
            "once the queue drained, the client is told the whole running total, the rises it waited through included"
        );
    }

    #[test]
    fn a_report_is_at_most_once_a_second_and_the_next_one_carries_every_rise_in_between() {
        let t0 = Instant::now();
        let second = Duration::from_secs(1);
        let mut report = DropReport::new(10);
        assert_eq!(report.due(10, t0), None, "no rise since connect");
        assert_eq!(report.due(13, t0), Some(3));
        assert_eq!(
            report.due(17, t0 + second / 2),
            None,
            "a second has not passed since the last report"
        );
        assert_eq!(
            report.due(17, t0 + second),
            Some(7),
            "the next report carries the rises it held back: 10 -> 17 is 7"
        );
        assert_eq!(
            report.due(17, t0 + second * 5),
            None,
            "the same total is never told twice"
        );
        assert_eq!(report.due(18, t0 + second * 6), Some(8));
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

    #[test]
    fn an_anchor_whose_link_clock_was_unreadable_is_sent_with_null_time_and_scale() {
        let a = RawAnchor {
            segment: 3,
            t: f64::NAN,
            wall: 1.7e9,
            mono: 12.5,
            scale: f64::NAN,
        };
        let ev: serde_json::Value = serde_json::to_value(anchor_event(&a)).unwrap();
        assert_eq!(ev["event"], "raw_segment");
        assert_eq!(ev["segment"], 3);
        assert!(ev["t"].is_null() && ev["scale"].is_null(), "{ev}");
        assert_eq!(ev["wall"].as_f64(), Some(1.7e9));
    }
}
