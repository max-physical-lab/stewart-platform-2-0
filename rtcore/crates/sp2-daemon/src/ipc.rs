//! Thread 3 (`ipc-bridge`): local Unix domain socket server bridging the
//! Python hub (`host/rtclient/`) to the lock-free `rtrb` queues.
//!
//! Client disconnect (`EOF`) immediately raises the atomic `estop` flag so
//! `rt-tick` brakes and holds within one 1.25 ms tick.

use std::fs;
use std::io;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{FileTypeExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::{Consumer, Producer};
use sp2_core::engine::EngineCmd;
use sp2_core::wire::PowerAction;

use crate::link_clock::LinkTime;
use crate::protocol::*;
use crate::rt_loop::StagedTrajectory;
use crate::serial_io::IpcToSerial;

const TAPE_BATCH_MAX: usize = 32;

pub struct IpcChannels {
    pub cmd_tx: Producer<RtCommand>,
    pub traj_tx: Producer<StagedTrajectory>,
    pub traj_recycle_rx: Consumer<StagedTrajectory>,
    pub serial_tx: Producer<IpcToSerial>,
    pub telem_rx: Consumer<TelemetrySnapshot>,
    pub tape_rx: Consumer<TapeSample>,
    pub ser_event_rx: Consumer<IpcEvent>,
    pub rt_event_rx: Consumer<RtEvent>,
    pub watch_event_rx: Consumer<IpcEvent>,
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
    estop: Arc<AtomicBool>,
    mut ch: IpcChannels,
) -> io::Result<()> {
    let listener = bind_secure_unix(sock_path)?;

    while !shutdown.load(Ordering::Relaxed) {
        while ch.telem_rx.pop().is_ok() {}
        while ch.tape_rx.pop().is_ok() {}
        while ch.ser_event_rx.pop().is_ok() {}
        while ch.rt_event_rx.pop().is_ok() {}
        while ch.watch_event_rx.pop().is_ok() {}
        while ch.traj_recycle_rx.pop().is_ok() {}

        match listener.accept() {
            Ok((stream, _)) => {
                serve_client(stream, &mut link, &shutdown, &estop, &mut ch);
                // Client disconnected -> immediately brake & hold!
                estop.store(true, Ordering::Release);
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(5));
            }
            Err(e) => {
                eprintln!("sp2-daemon ipc accept error: {e}");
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

fn serve_client(
    mut stream: UnixStream,
    link: &mut LinkTime,
    shutdown: &AtomicBool,
    estop: &AtomicBool,
    ch: &mut IpcChannels,
) {
    if stream.set_nonblocking(true).is_err() {
        return;
    }
    let mut reader = FrameReader::new();
    let mut tape_buf = Vec::with_capacity(TAPE_BATCH_MAX * TAPE_SAMPLE_BYTES);

    while !shutdown.load(Ordering::Relaxed) {
        while ch.traj_recycle_rx.pop().is_ok() {}

        let _ = poll_readable(&stream, 2);
        loop {
            match reader.try_read(&mut stream) {
                Ok(Some((kind, payload))) => {
                    if !handle_client_frame(&mut stream, kind, &payload, link, shutdown, estop, ch)
                    {
                        return;
                    }
                }
                Ok(None) => break,
                Err(_) => return,
            }
        }

        if !flush_to_client(&mut stream, ch, &mut tape_buf) {
            return;
        }
    }
}

fn handle_client_frame(
    stream: &mut UnixStream,
    kind: u8,
    payload: &[u8],
    link: &mut LinkTime,
    shutdown: &AtomicBool,
    estop: &AtomicBool,
    ch: &mut IpcChannels,
) -> bool {
    match kind {
        KIND_BIN_POSE => match decode_fast_target(payload) {
            Some((pose, ttl_s)) => {
                // Expiry is link time, the clock the engine's `t` runs on (#1309): a TTL counts link seconds.
                let expires_at = link.now() + ttl_s.clamp(0.005, 5.0);
                let _ = ch.cmd_tx.push(RtCommand {
                    ipc_id: None,
                    cmd: EngineCmd::SetPoseTarget { pose, expires_at },
                });
                true
            }
            None => send_event(
                stream,
                &IpcEvent::Reply {
                    id: 0,
                    ok: false,
                    text: "invalid binary pose target".to_string(),
                },
            ),
        },
        KIND_BIN_CRANK => match decode_fast_target(payload) {
            Some((q, ttl_s)) => {
                let expires_at = link.now() + ttl_s.clamp(0.005, 5.0);
                let _ = ch.cmd_tx.push(RtCommand {
                    ipc_id: None,
                    cmd: EngineCmd::SetCrankTarget { q, expires_at },
                });
                true
            }
            None => send_event(
                stream,
                &IpcEvent::Reply {
                    id: 0,
                    ok: false,
                    text: "invalid binary crank target".to_string(),
                },
            ),
        },
        KIND_JSON_CMD => match serde_json::from_slice::<IpcCommand>(payload) {
            Ok(cmd) => dispatch_json_cmd(stream, cmd, shutdown, estop, ch),
            Err(e) => send_event(
                stream,
                &IpcEvent::Reply {
                    id: 0,
                    ok: false,
                    text: format!("invalid JSON command: {e}"),
                },
            ),
        },
        other => {
            let _ = send_event(
                stream,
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

fn push_rt_cmd(stream: &mut UnixStream, id: u64, cmd: EngineCmd, ch: &mut IpcChannels) -> bool {
    if ch
        .cmd_tx
        .push(RtCommand {
            ipc_id: Some(id),
            cmd,
        })
        .is_err()
    {
        return send_event(
            stream,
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
    stream: &mut UnixStream,
    cmd: IpcCommand,
    shutdown: &AtomicBool,
    estop: &AtomicBool,
    ch: &mut IpcChannels,
) -> bool {
    match cmd {
        IpcCommand::Ping { id } => send_event(
            stream,
            &IpcEvent::Reply {
                id,
                ok: true,
                text: "pong".to_string(),
            },
        ),
        IpcCommand::Stop { id } => {
            estop.store(true, Ordering::Release);
            push_rt_cmd(stream, id, EngineCmd::Stop, ch)
        }
        IpcCommand::Hold { id } => push_rt_cmd(stream, id, EngineCmd::Hold, ch),
        IpcCommand::Power { id, action, leg } => match PowerAction::parse(&action) {
            Ok(act) => {
                // On Power(stop), freeze engine trim/hold without triggering a second duplicate
                // PowerStop frame from rt-tick; the single POWER(stop) goes via ipc_rx -> G474.
                if act == PowerAction::Stop {
                    let _ = ch.cmd_tx.push(RtCommand {
                        ipc_id: None,
                        cmd: EngineCmd::Stop,
                    });
                }
                forward_serial(
                    stream,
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
                stream,
                &IpcEvent::Reply {
                    id,
                    ok: false,
                    text: e.0,
                },
            ),
        },
        IpcCommand::Origin { id, turns } => {
            forward_serial(stream, id, IpcToSerial::Origin { ipc_id: id, turns }, ch)
        }
        IpcCommand::Config { id, cfg } => {
            forward_serial(stream, id, IpcToSerial::Config { ipc_id: id, cfg }, ch)
        }
        IpcCommand::Diag { id, wait_s } => {
            forward_serial(stream, id, IpcToSerial::Diag { ipc_id: id, wait_s }, ch)
        }
        IpcCommand::Fan { id, level } => {
            forward_serial(stream, id, IpcToSerial::Fan { ipc_id: id, level }, ch)
        }
        IpcCommand::Light { id, level } => {
            forward_serial(stream, id, IpcToSerial::Light { ipc_id: id, level }, ch)
        }
        IpcCommand::Mpwr { id, level } => {
            forward_serial(stream, id, IpcToSerial::Mpwr { ipc_id: id, level }, ch)
        }
        IpcCommand::Aux { id, text } => {
            forward_serial(stream, id, IpcToSerial::Aux { ipc_id: id, text }, ch)
        }
        IpcCommand::LoadTrajectory {
            id,
            traj_id,
            dt,
            poses,
        } => {
            if ch
                .traj_tx
                .push(StagedTrajectory {
                    ipc_id: id,
                    traj_id,
                    dt,
                    poses,
                })
                .is_err()
            {
                return send_event(
                    stream,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: "trajectory queue full".to_string(),
                    },
                );
            }
            true
        }
        // The RT loop owns the start time: it stamps `start_t` with its protocol clock when it drains
        // the command (rt_loop.rs). The NaN below is a placeholder, never read; the engine would refuse
        // it (tick.rs apply_cmd).
        IpcCommand::StartTrajectory { id } => push_rt_cmd(
            stream,
            id,
            EngineCmd::StartTrajectory { start_t: f64::NAN },
            ch,
        ),
        IpcCommand::SetCalZero { id, cal } => {
            push_rt_cmd(stream, id, EngineCmd::SetCalZero(cal), ch)
        }
        IpcCommand::ClearTrip { id } => push_rt_cmd(stream, id, EngineCmd::ClearTrip, ch),
        IpcCommand::Shutdown { id } => {
            let _ = send_event(
                stream,
                &IpcEvent::Reply {
                    id,
                    ok: true,
                    text: "shutting down".to_string(),
                },
            );
            estop.store(true, Ordering::Release);
            shutdown.store(true, Ordering::Release);
            false
        }
    }
}

fn forward_serial(
    stream: &mut UnixStream,
    id: u64,
    rpc: IpcToSerial,
    ch: &mut IpcChannels,
) -> bool {
    if ch.serial_tx.push(rpc).is_err() {
        return send_event(
            stream,
            &IpcEvent::Reply {
                id,
                ok: false,
                text: "serial RPC queue full".to_string(),
            },
        );
    }
    true
}

fn flush_to_client(stream: &mut UnixStream, ch: &mut IpcChannels, tape_buf: &mut Vec<u8>) -> bool {
    while let Ok(ev) = ch.ser_event_rx.pop() {
        if !send_event(stream, &ev) {
            return false;
        }
    }
    while let Ok(ev) = ch.rt_event_rx.pop() {
        if !send_event(stream, &ev.into_ipc()) {
            return false;
        }
    }
    while let Ok(ev) = ch.watch_event_rx.pop() {
        if !send_event(stream, &ev) {
            return false;
        }
    }
    let mut newest = None;
    while let Ok(snap) = ch.telem_rx.pop() {
        newest = Some(snap);
    }
    if let Some(snap) = newest {
        let bytes = snap.to_bytes();
        if write_frame_bounded(stream, KIND_BIN_TELEMETRY, &bytes).is_err() {
            return false;
        }
    }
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
    tape_buf.is_empty() || write_frame_bounded(stream, KIND_BIN_TAPE, tape_buf).is_ok()
}

fn write_frame_bounded(stream: &mut UnixStream, kind: u8, payload: &[u8]) -> io::Result<()> {
    let mut raw = Vec::with_capacity(5 + payload.len());
    write_ipc_frame(&mut raw, kind, payload)?;
    let mut written = 0;
    let deadline = Instant::now() + Duration::from_millis(20);
    while written < raw.len() {
        match io::Write::write(stream, &raw[written..]) {
            Ok(0) => {
                return Err(io::Error::new(
                    io::ErrorKind::WriteZero,
                    "ipc client write zero",
                ));
            }
            Ok(n) => written += n,
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                ) =>
            {
                let now = Instant::now();
                if now >= deadline {
                    return Err(io::Error::new(
                        io::ErrorKind::TimedOut,
                        "ipc client write timeout",
                    ));
                }
                let mut pfd = libc::pollfd {
                    fd: stream.as_raw_fd(),
                    events: libc::POLLOUT,
                    revents: 0,
                };
                let rem = ((deadline - now).as_millis() as i32).clamp(1, 10);
                // SAFETY: valid pollfd pointer.
                let _ = unsafe { libc::poll(&mut pfd, 1, rem) };
            }
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

fn send_event(stream: &mut UnixStream, ev: &IpcEvent) -> bool {
    match serde_json::to_vec(ev) {
        Ok(bytes) => write_frame_bounded(stream, KIND_JSON_EVENT, &bytes).is_ok(),
        Err(_) => false,
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;

    use rtrb::RingBuffer;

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

    /// #1309: a binary target's TTL counts link seconds, the clock the engine's `t` runs on. The link clock reads 1 s at the
    /// start and runs at a quarter of the wall clock, and the wall clock reads about 0 s. The expiry is the link clock's reading
    /// plus the TTL, not the wall clock's plus the TTL.
    #[test]
    fn binary_targets_expire_on_the_link_clock() {
        let path = clock_file("scale-quarter", [1.0, 0.0, monotonic_s() - 4.0, 0.25]);
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
        let (cmd_tx, mut cmd_rx) = RingBuffer::<RtCommand>::new(8);
        let (traj_tx, _traj_rx) = RingBuffer::<StagedTrajectory>::new(4);
        let (_recycle_tx, traj_recycle_rx) = RingBuffer::<StagedTrajectory>::new(4);
        let (serial_tx, _serial_rx) = RingBuffer::<IpcToSerial>::new(8);
        let (_telem_tx, telem_rx) = RingBuffer::<TelemetrySnapshot>::new(8);
        let (_tape_tx, tape_rx) = RingBuffer::<TapeSample>::new(8);
        let (_ser_event_tx, ser_event_rx) = RingBuffer::<IpcEvent>::new(8);
        let (_rt_event_tx, rt_event_rx) = RingBuffer::<RtEvent>::new(8);
        let (_watch_event_tx, watch_event_rx) = RingBuffer::<IpcEvent>::new(8);
        let mut ch = IpcChannels {
            cmd_tx,
            traj_tx,
            traj_recycle_rx,
            serial_tx,
            telem_rx,
            tape_rx,
            ser_event_rx,
            rt_event_rx,
            watch_event_rx,
        };
        let (mut stream, _peer) = UnixStream::pair().unwrap();
        let (shutdown, estop) = (AtomicBool::new(false), AtomicBool::new(false));
        let ttl = 1.0;
        for kind in [KIND_BIN_POSE, KIND_BIN_CRANK] {
            let payload = target_payload(0.0, ttl);
            let before = link.now();
            assert!(handle_client_frame(
                &mut stream,
                kind,
                &payload,
                &mut link,
                &shutdown,
                &estop,
                &mut ch,
            ));
            let after = link.now();
            // A command that is not a target reads as NaN, which fails the range check below.
            let expires_at = match cmd_rx.pop().unwrap().cmd {
                EngineCmd::SetPoseTarget { expires_at, .. }
                | EngineCmd::SetCrankTarget { expires_at, .. } => expires_at,
                _ => f64::NAN,
            };
            assert!(
                (before + ttl..=after + ttl).contains(&expires_at),
                "kind {kind:#x}: the expiry {expires_at} is not the link clock {before}..{after} plus the TTL {ttl}"
            );
        }
        fs::remove_file(&path).unwrap();
    }
}
