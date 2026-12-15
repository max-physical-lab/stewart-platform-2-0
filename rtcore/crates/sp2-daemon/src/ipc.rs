//! Thread 3 (`ipc-bridge`): local Unix domain socket server bridging the
//! Python hub (`host/rtclient/`) to the lock-free `rtrb` queues.
//!
//! Client disconnect (`EOF`) immediately raises the atomic `estop` flag so
//! `rt-tick` brakes and holds within one 1.25 ms tick.

use std::fs;
use std::io;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::{Consumer, Producer};
use sp2_core::engine::EngineCmd;
use sp2_core::wire::PowerAction;

use crate::os_rt::elapsed_s;
use crate::protocol::*;
use crate::rt_loop::StagedTrajectory;
use crate::serial_io::IpcToSerial;

const TAPE_BATCH_MAX: usize = 32;

pub struct IpcChannels {
    pub cmd_tx: Producer<EngineCmd>,
    pub traj_tx: Producer<StagedTrajectory>,
    pub serial_tx: Producer<IpcToSerial>,
    pub telem_rx: Consumer<TelemetrySnapshot>,
    pub tape_rx: Consumer<TapeSample>,
    pub ser_event_rx: Consumer<IpcEvent>,
    pub rt_event_rx: Consumer<IpcEvent>,
}

pub fn run_ipc_thread(
    sock_path: &Path,
    origin: Instant,
    shutdown: Arc<AtomicBool>,
    estop: Arc<AtomicBool>,
    mut ch: IpcChannels,
) -> io::Result<()> {
    if sock_path.exists() {
        let _ = fs::remove_file(sock_path);
    }
    if let Some(parent) = sock_path.parent() {
        fs::create_dir_all(parent)?;
    }
    let listener = UnixListener::bind(sock_path)?;
    listener.set_nonblocking(true)?;

    while !shutdown.load(Ordering::Relaxed) {
        // Drain stale ring data while no client is attached so buffers stay fresh.
        while ch.telem_rx.pop().is_ok() {}
        while ch.tape_rx.pop().is_ok() {}
        while ch.ser_event_rx.pop().is_ok() {}
        while ch.rt_event_rx.pop().is_ok() {}

        match listener.accept() {
            Ok((stream, _)) => {
                serve_client(stream, origin, &shutdown, &estop, &mut ch);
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

fn serve_client(
    mut stream: UnixStream,
    origin: Instant,
    shutdown: &AtomicBool,
    estop: &AtomicBool,
    ch: &mut IpcChannels,
) {
    let _ = stream.set_read_timeout(Some(Duration::from_millis(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(20)));
    let mut tape_buf = Vec::with_capacity(TAPE_BATCH_MAX * TAPE_SAMPLE_BYTES);

    while !shutdown.load(Ordering::Relaxed) {
        match read_ipc_frame(&mut stream) {
            Ok((kind, payload)) => {
                if !handle_client_frame(&mut stream, kind, &payload, origin, shutdown, estop, ch) {
                    return;
                }
            }
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock
                        | io::ErrorKind::TimedOut
                        | io::ErrorKind::Interrupted
                ) => {}
            Err(_) => return,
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
    origin: Instant,
    shutdown: &AtomicBool,
    estop: &AtomicBool,
    ch: &mut IpcChannels,
) -> bool {
    match kind {
        KIND_BIN_POSE => {
            if let Some((pose, ttl_s)) = decode_fast_target(payload) {
                let expires_at = elapsed_s(origin) + ttl_s.clamp(0.005, 5.0);
                let _ = ch
                    .cmd_tx
                    .push(EngineCmd::SetPoseTarget { pose, expires_at });
            }
            true
        }
        KIND_BIN_CRANK => {
            if let Some((q, ttl_s)) = decode_fast_target(payload) {
                let expires_at = elapsed_s(origin) + ttl_s.clamp(0.005, 5.0);
                let _ = ch.cmd_tx.push(EngineCmd::SetCrankTarget { q, expires_at });
            }
            true
        }
        KIND_JSON_CMD => match serde_json::from_slice::<IpcCommand>(payload) {
            Ok(cmd) => dispatch_json_cmd(stream, cmd, origin, shutdown, estop, ch),
            Err(e) => send_event(
                stream,
                &IpcEvent::Reply {
                    id: 0,
                    ok: false,
                    text: format!("invalid JSON command: {e}"),
                },
            ),
        },
        _ => true,
    }
}

fn dispatch_json_cmd(
    stream: &mut UnixStream,
    cmd: IpcCommand,
    origin: Instant,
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
            let _ = ch.cmd_tx.push(EngineCmd::Stop);
            send_event(
                stream,
                &IpcEvent::Reply {
                    id,
                    ok: true,
                    text: "stop".to_string(),
                },
            )
        }
        IpcCommand::Hold { id } => {
            let ok = ch.cmd_tx.push(EngineCmd::Hold).is_ok();
            send_event(
                stream,
                &IpcEvent::Reply {
                    id,
                    ok,
                    text: if ok { "hold" } else { "cmd queue full" }.to_string(),
                },
            )
        }
        IpcCommand::Power { id, action, leg } => match PowerAction::parse(&action) {
            Ok(act) => {
                if act == PowerAction::Stop {
                    estop.store(true, Ordering::Release);
                }
                if ch
                    .serial_tx
                    .push(IpcToSerial::Power {
                        ipc_id: id,
                        action: act,
                        leg,
                    })
                    .is_err()
                {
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
        IpcCommand::StartTrajectory { id } => {
            let ok = ch
                .cmd_tx
                .push(EngineCmd::StartTrajectory {
                    start_t: elapsed_s(origin),
                })
                .is_ok();
            send_event(
                stream,
                &IpcEvent::Reply {
                    id,
                    ok,
                    text: if ok { "started" } else { "cmd queue full" }.to_string(),
                },
            )
        }
        IpcCommand::SetCalZero { id, cal } => {
            let ok = ch.cmd_tx.push(EngineCmd::SetCalZero(cal)).is_ok();
            send_event(
                stream,
                &IpcEvent::Reply {
                    id,
                    ok,
                    text: if ok { "cal set" } else { "cmd queue full" }.to_string(),
                },
            )
        }
        IpcCommand::ClearTrip { id } => {
            let ok = ch.cmd_tx.push(EngineCmd::ClearTrip).is_ok();
            send_event(
                stream,
                &IpcEvent::Reply {
                    id,
                    ok,
                    text: if ok { "cleared" } else { "cmd queue full" }.to_string(),
                },
            )
        }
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
    // 1. Drain events first so RPC replies and trip notices return with minimal latency.
    while let Ok(ev) = ch.ser_event_rx.pop() {
        if !send_event(stream, &ev) {
            return false;
        }
    }
    while let Ok(ev) = ch.rt_event_rx.pop() {
        if !send_event(stream, &ev) {
            return false;
        }
    }
    // 2. Send newest telemetry snapshot (coalesce any older unread ones).
    let mut newest = None;
    while let Ok(snap) = ch.telem_rx.pop() {
        newest = Some(snap);
    }
    if let Some(snap) = newest {
        let bytes = snap.to_bytes();
        if write_ipc_frame(stream, KIND_BIN_TELEMETRY, &bytes).is_err() {
            return false;
        }
    }
    // 3. Batch up to TAPE_BATCH_MAX 800 Hz tape samples per write.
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
    tape_buf.is_empty() || write_ipc_frame(stream, KIND_BIN_TAPE, tape_buf).is_ok()
}

fn send_event(stream: &mut UnixStream, ev: &IpcEvent) -> bool {
    match serde_json::to_vec(ev) {
        Ok(bytes) => write_ipc_frame(stream, KIND_JSON_EVENT, &bytes).is_ok(),
        Err(_) => false,
    }
}
