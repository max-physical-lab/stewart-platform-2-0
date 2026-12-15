//! Thread 2 (`serial-io`): non-blocking POSIX serial/pty transport, G474
//! handshake, COBS+CRC framing, and link supervision.
//!
//! Runs completely decoupled from `rt-tick` via `rtrb` ring buffers so even a
//! 170 ms USB bulk-out stall never blocks the 800 Hz state machine.

use std::collections::HashMap;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::{Consumer, Producer};
use sp2_core::LEGS;
use sp2_core::engine::StatusSnapshot;
use sp2_core::wire::*;

use crate::os_rt::elapsed_s;
use crate::protocol::IpcEvent;
use crate::serial_handshake::{handshake, maybe_resend_config};
use crate::serial_port::PortFd;

pub const LINK_TIMEOUT_S: f64 = 0.05;
const REPLY_TIMEOUT_S: f64 = 0.5;
const RECONNECT_MIN_MS: u64 = 250;
const RECONNECT_MAX_MS: u64 = 2000;

/// Calibration/wiring sent during G474 handshake when board config differs.
#[derive(Debug, Clone)]
pub struct SerialConfig {
    pub device: String,
    pub expected_fw: Option<u32>,
    pub addr: [u8; LEGS],
    pub sign: [i8; LEGS],
    pub turns: [i16; LEGS],
    pub current: [u16; LEGS],
    pub q_ref: Option<[Option<f32>; LEGS]>,
    pub link_timeout_s: f64,
}

impl SerialConfig {
    pub fn expected_crc(&self) -> u32 {
        config_crc(&self.addr, &self.sign, &self.turns, &self.current)
    }
}

/// Outbound messages from `rt-tick` (highest priority) into `serial-io`.
#[derive(Debug, Clone, Copy)]
pub enum RtToSerial {
    Target { tag_s: f64, q: [f64; LEGS] },
    PowerStop,
}

/// Outbound RPC commands from `ipc-bridge` into `serial-io`.
#[derive(Debug, Clone)]
pub enum IpcToSerial {
    Power {
        ipc_id: u64,
        action: PowerAction,
        leg: Option<u8>,
    },
    Origin {
        ipc_id: u64,
        turns: [i16; LEGS],
    },
    Fan {
        ipc_id: u64,
        level: u16,
    },
    Light {
        ipc_id: u64,
        level: u16,
    },
    Mpwr {
        ipc_id: u64,
        level: u8,
    },
    Aux {
        ipc_id: u64,
        text: String,
    },
}

/// Status update from `serial-io` to `rt-tick` (all `Copy`, zero heap).
#[derive(Debug, Clone, Copy)]
pub struct SerialToRt {
    pub link_up: bool,
    pub status: Option<StatusSnapshot>,
}

pub(crate) fn to_snapshot(m: &StatusMsg) -> StatusSnapshot {
    StatusSnapshot {
        seq: m.seq,
        board_state: m.status.state,
        drives: m.status.drives,
        clearable: m.status.clearable,
        now_s: m.status.now,
        off_s: m.status.off,
        t_s: m.status.t,
        q_rad: m.status.q,
        qok: m.qok,
        tgt: m.tgt,
        ack: m.ack,
        cfg: m.cfg,
        fw: m.fw,
        back_mask: m.status.back_mask,
    }
}

pub struct SerialChannels {
    pub rt_rx: Consumer<RtToSerial>,
    pub ipc_rx: Consumer<IpcToSerial>,
    pub rt_tx: Producer<SerialToRt>,
    pub event_tx: Producer<IpcEvent>,
}

pub fn run_serial_thread(
    cfg: SerialConfig,
    origin: Instant,
    shutdown: Arc<AtomicBool>,
    power_stop_pending: Arc<AtomicBool>,
    mut ch: SerialChannels,
) {
    let mut seq: u16 = 0;
    let mut backoff_ms = RECONNECT_MIN_MS;
    while !shutdown.load(Ordering::Relaxed) {
        drain_offline(&mut ch, "link offline");
        power_stop_pending.store(false, Ordering::Release);
        let _ = ch.rt_tx.push(SerialToRt {
            link_up: false,
            status: None,
        });
        let port = match PortFd::open(&cfg.device) {
            Ok(p) => p,
            Err(e) => {
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: false,
                    reason: format!("open {}: {e}", cfg.device),
                });
                sleep_interruptible(&shutdown, backoff_ms);
                backoff_ms = (backoff_ms * 2).min(RECONNECT_MAX_MS);
                continue;
            }
        };
        let mut dec = Decoder::new();
        match handshake(&port, &cfg, &mut dec, &mut seq, origin, &shutdown) {
            Ok((first_snap, initial_mpwr)) => {
                backoff_ms = RECONNECT_MIN_MS;
                drain_offline(&mut ch, "stale command queued before reconnect");
                power_stop_pending.store(false, Ordering::Release);
                let _ = ch.rt_tx.push(SerialToRt {
                    link_up: true,
                    status: Some(first_snap),
                });
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: true,
                    reason: "connected".to_string(),
                });
                if let Some(on) = initial_mpwr {
                    let _ = ch.event_tx.push(IpcEvent::MotorSupply { on });
                }
                let why = pump_connected(
                    &port,
                    &cfg,
                    &mut dec,
                    &mut seq,
                    origin,
                    &shutdown,
                    &power_stop_pending,
                    initial_mpwr,
                    &mut ch,
                );
                // Best-effort brake-and-hold stop on loss or shutdown (0x00 resync + 10 ms drain).
                seq = seq.wrapping_add(1);
                if let Ok(bytes) = encode(&WireMsg::Power(PowerCmd {
                    seq,
                    action: PowerAction::Stop,
                    leg: None,
                })) {
                    let _ = port.write_resync_frame(&bytes, 20);
                    thread::sleep(Duration::from_millis(10));
                }
                drain_offline(&mut ch, &why);
                let _ = ch.rt_tx.push(SerialToRt {
                    link_up: false,
                    status: None,
                });
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: false,
                    reason: why,
                });
            }
            Err(why) => {
                drain_offline(&mut ch, &why);
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: false,
                    reason: format!("handshake: {why}"),
                });
                sleep_interruptible(&shutdown, backoff_ms);
                backoff_ms = (backoff_ms * 2).min(RECONNECT_MAX_MS);
            }
        }
    }
}

fn ipc_id_of(rpc: &IpcToSerial) -> u64 {
    match rpc {
        IpcToSerial::Power { ipc_id, .. }
        | IpcToSerial::Origin { ipc_id, .. }
        | IpcToSerial::Fan { ipc_id, .. }
        | IpcToSerial::Light { ipc_id, .. }
        | IpcToSerial::Mpwr { ipc_id, .. }
        | IpcToSerial::Aux { ipc_id, .. } => *ipc_id,
    }
}

fn drain_offline(ch: &mut SerialChannels, why: &str) {
    while ch.rt_rx.pop().is_ok() {}
    while let Ok(rpc) = ch.ipc_rx.pop() {
        let _ = ch.event_tx.push(IpcEvent::Reply {
            id: ipc_id_of(&rpc),
            ok: false,
            text: format!("refused: {why}"),
        });
    }
}

fn sleep_interruptible(shutdown: &AtomicBool, total_ms: u64) {
    let end = Instant::now() + Duration::from_millis(total_ms);
    while !shutdown.load(Ordering::Relaxed) && Instant::now() < end {
        thread::sleep(Duration::from_millis(20));
    }
}

#[allow(clippy::too_many_arguments)]
fn pump_connected(
    port: &PortFd,
    cfg: &SerialConfig,
    dec: &mut Decoder,
    seq: &mut u16,
    origin: Instant,
    shutdown: &AtomicBool,
    power_stop_pending: &AtomicBool,
    mut last_mpwr: Option<bool>,
    ch: &mut SerialChannels,
) -> String {
    let mut buf = [0u8; 4096];
    let mut last_rx = elapsed_s(origin);
    let mut last_cfg_sent = f64::NEG_INFINITY;
    let want_crc = cfg.expected_crc();
    let mut pending: HashMap<u16, (u64, f64)> = HashMap::new();

    while !shutdown.load(Ordering::Relaxed) {
        if let Err(why) = flush_outbound(port, seq, origin, power_stop_pending, ch, &mut pending) {
            fail_pending(&mut pending, &mut ch.event_tx, &why);
            return why;
        }
        match port.poll_read(1) {
            Ok(true) => match port.read_nonblock(&mut buf) {
                Ok(n) if n > 0 => {
                    for msg in dec.feed(&buf[..n]) {
                        if let WireMsg::Status(ref s) = msg {
                            let rx_now = elapsed_s(origin);
                            last_rx = rx_now;
                            maybe_resend_config(
                                port,
                                cfg,
                                want_crc,
                                s,
                                seq,
                                rx_now,
                                &mut last_cfg_sent,
                            );
                        }
                        handle_wire_msg(msg, ch, &mut pending, &mut last_mpwr);
                    }
                }
                Ok(_) => {}
                Err(e) => {
                    let why = format!("read: {e}");
                    fail_pending(&mut pending, &mut ch.event_tx, &why);
                    return why;
                }
            },
            Ok(false) => {}
            Err(e) => {
                let why = format!("poll: {e}");
                fail_pending(&mut pending, &mut ch.event_tx, &why);
                return why;
            }
        }
        let now = elapsed_s(origin);
        expire_pending(&mut pending, now, &mut ch.event_tx);
        if now - last_rx > cfg.link_timeout_s {
            let why = format!("STATUS silence > {:.0} ms", cfg.link_timeout_s * 1e3);
            fail_pending(&mut pending, &mut ch.event_tx, &why);
            return why;
        }
    }
    "shutdown".to_string()
}

fn flush_outbound(
    port: &PortFd,
    seq: &mut u16,
    origin: Instant,
    power_stop_pending: &AtomicBool,
    ch: &mut SerialChannels,
    pending: &mut HashMap<u16, (u64, f64)>,
) -> Result<(), String> {
    let mut latest_target: Option<(f64, [f64; LEGS])> = None;
    let mut stop_now = power_stop_pending.swap(false, Ordering::AcqRel);
    while let Ok(item) = ch.rt_rx.pop() {
        match item {
            RtToSerial::PowerStop => stop_now = true,
            RtToSerial::Target { tag_s, q } => latest_target = Some((tag_s, q)),
        }
    }
    if stop_now {
        *seq = seq.wrapping_add(1);
        let bytes = encode(&WireMsg::Power(PowerCmd {
            seq: *seq,
            action: PowerAction::Stop,
            leg: None,
        }))
        .map_err(|e| e.0)?;
        port.write_resync_frame(&bytes, 80)
            .map_err(|e| format!("write stop: {e}"))?;
        // Reject any queued IPC RPCs (e.g. stale Power(enable)) so they cannot override stop.
        drain_offline(ch, "superseded by emergency stop");
        return Ok(());
    } else if let Some((tag_s, q)) = latest_target {
        let bytes = encode(&WireMsg::Target(Target { tag_s, q })).map_err(|e| e.0)?;
        port.write_all_bounded(&bytes, 80)
            .map_err(|e| format!("write TARGET: {e}"))?;
    }
    while let Ok(rpc) = ch.ipc_rx.pop() {
        *seq = seq.wrapping_add(1);
        let s = *seq;
        let (ipc_id, msg) = match rpc {
            IpcToSerial::Power {
                ipc_id,
                action,
                leg,
            } => (
                ipc_id,
                WireMsg::Power(PowerCmd {
                    seq: s,
                    action,
                    leg,
                }),
            ),
            IpcToSerial::Origin { ipc_id, turns } => {
                (ipc_id, WireMsg::Origin(OriginCmd { seq: s, turns }))
            }
            IpcToSerial::Fan { ipc_id, level } => (ipc_id, WireMsg::Fan(FanCmd { seq: s, level })),
            IpcToSerial::Light { ipc_id, level } => {
                (ipc_id, WireMsg::Light(LightCmd { seq: s, level }))
            }
            IpcToSerial::Mpwr { ipc_id, level } => {
                (ipc_id, WireMsg::Mpwr(MpwrCmd { seq: s, level }))
            }
            IpcToSerial::Aux { ipc_id, text } => (ipc_id, WireMsg::Aux(AuxCmd { seq: s, text })),
        };
        match encode(&msg) {
            Ok(bytes) => {
                port.write_all_bounded(&bytes, 80)
                    .map_err(|e| format!("write RPC: {e}"))?;
                pending.insert(s, (ipc_id, elapsed_s(origin) + REPLY_TIMEOUT_S));
            }
            Err(e) => {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: ipc_id,
                    ok: false,
                    text: e.0,
                });
            }
        }
    }
    Ok(())
}

fn handle_wire_msg(
    msg: WireMsg,
    ch: &mut SerialChannels,
    pending: &mut HashMap<u16, (u64, f64)>,
    last_mpwr: &mut Option<bool>,
) {
    match msg {
        WireMsg::Status(s) => {
            let _ = ch.rt_tx.push(SerialToRt {
                link_up: true,
                status: Some(to_snapshot(&s)),
            });
        }
        WireMsg::Health(h) => {
            if let Some(m) = h.mpwr
                && *last_mpwr != Some(m.on)
            {
                *last_mpwr = Some(m.on);
                let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            }
        }
        WireMsg::Reply(r) => {
            if let Some((ipc_id, _)) = pending.remove(&r.seq) {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: ipc_id,
                    ok: r.ok,
                    text: r.text,
                });
            }
        }
        WireMsg::FanState(f) => {
            if let Some((ipc_id, _)) = pending.remove(&f.seq) {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: ipc_id,
                    ok: true,
                    text: format!(
                        "level={} pm={} duty={} kick={}",
                        f.level, f.pm, f.duty, f.kick
                    ),
                });
            }
        }
        WireMsg::LightState(l) => {
            if let Some((ipc_id, _)) = pending.remove(&l.seq) {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: ipc_id,
                    ok: true,
                    text: format!("level={}", l.level),
                });
            }
        }
        WireMsg::MpwrState(m) => {
            if *last_mpwr != Some(m.on) {
                *last_mpwr = Some(m.on);
                let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            }
            if let Some((ipc_id, _)) = pending.remove(&m.seq) {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: ipc_id,
                    ok: true,
                    text: format!("on={} ms={} dwell_ms={}", m.on, m.ms, m.dwell_ms),
                });
            }
        }
        WireMsg::AuxLine(a) => {
            let _ = ch.event_tx.push(IpcEvent::AuxLine {
                seq: a.seq,
                text: a.text,
            });
        }
        _ => {}
    }
}

fn expire_pending(
    pending: &mut HashMap<u16, (u64, f64)>,
    now: f64,
    event_tx: &mut Producer<IpcEvent>,
) {
    pending.retain(|_, (ipc_id, deadline)| {
        if now >= *deadline {
            let _ = event_tx.push(IpcEvent::Reply {
                id: *ipc_id,
                ok: false,
                text: "reply timeout".to_string(),
            });
            false
        } else {
            true
        }
    });
}

fn fail_pending(
    pending: &mut HashMap<u16, (u64, f64)>,
    event_tx: &mut Producer<IpcEvent>,
    why: &str,
) {
    for (_, (ipc_id, _)) in pending.drain() {
        let _ = event_tx.push(IpcEvent::Reply {
            id: ipc_id,
            ok: false,
            text: format!("link lost: {why}"),
        });
    }
}
