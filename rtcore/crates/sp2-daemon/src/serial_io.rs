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
use sp2_core::clock::ClockModel;
use sp2_core::engine::StatusSnapshot;
use sp2_core::wire::*;

use crate::os_rt::elapsed_s;
use crate::protocol::{ConfigPatch, IpcEvent};
use crate::serial_handshake::{
    ConnState, expire_pending, fail_pending, handle_wire_msg, handshake, maybe_resend_config,
    read_diag_log,
};
use crate::serial_port::PortFd;

pub const LINK_TIMEOUT_S: f64 = 0.05;
// The G474's FW_READ_FRESH, below its FW_USB_QUIET. Keep the parity test below.
const MOTION_READ_MAX_AGE_S: f64 = 0.1;
const STATUS_CLOCK_RISE: f64 = 200e-6;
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
    pub adoptable: Vec<u32>,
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
    Target(Target),
    PowerStop,
}

/// Outbound RPC commands from `ipc-bridge` into `serial-io`.
#[derive(Debug, Clone)]
pub enum IpcToSerial {
    ResumeMotion {
        ipc_id: u64,
        epoch: u32,
    },
    Power {
        ipc_id: u64,
        action: PowerAction,
        leg: Option<u8>,
    },
    Origin {
        ipc_id: u64,
        turns: [i16; LEGS],
    },
    Config {
        ipc_id: u64,
        cfg: ConfigPatch,
    },
    Diag {
        ipc_id: u64,
        wait_s: f64,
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
    pub motion_epoch: u32,
    pub motion_held: bool,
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
    mut cfg: SerialConfig,
    origin: Instant,
    shutdown: Arc<AtomicBool>,
    power_stop_pending: Arc<AtomicBool>,
    mut ch: SerialChannels,
) {
    let mut seq: u16 = 0;
    let mut backoff_ms = RECONNECT_MIN_MS;
    // Preserve the uplink baseline when reopening the pipe. A late burst is not
    // a new offset, however large; only a backwards board clock starts it over.
    let mut status_clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
    while !shutdown.load(Ordering::Relaxed) {
        drain_offline(&mut ch, "link offline");
        power_stop_pending.store(false, Ordering::Release);
        let _ = ch.rt_tx.push(SerialToRt {
            link_up: false,
            status: None,
            motion_epoch: 0,
            motion_held: false,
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
                    motion_epoch: 0,
                    motion_held: false,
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
                    &mut cfg,
                    &mut dec,
                    &mut seq,
                    origin,
                    &shutdown,
                    &power_stop_pending,
                    &mut ch,
                    &mut status_clock,
                    first_snap.now_s,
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
                    motion_epoch: 0,
                    motion_held: false,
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
        IpcToSerial::ResumeMotion { ipc_id, .. }
        | IpcToSerial::Power { ipc_id, .. }
        | IpcToSerial::Origin { ipc_id, .. }
        | IpcToSerial::Config { ipc_id, .. }
        | IpcToSerial::Diag { ipc_id, .. }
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
    cfg: &mut SerialConfig,
    dec: &mut Decoder,
    seq: &mut u16,
    origin: Instant,
    shutdown: &AtomicBool,
    power_stop_pending: &AtomicBool,
    ch: &mut SerialChannels,
    status_clock: &mut ClockModel,
    first_stamp: f64,
) -> String {
    let mut buf = [0u8; 4096];
    let mut st = ConnState {
        pending: HashMap::new(),
        pending_origins: HashMap::new(),
        last_rx: elapsed_s(origin),
        last_cfg_sent: f64::NEG_INFINITY,
        driving: false,
        last_fault: None,
        quiet: None,
        motion_epoch: 0,
        resume_pending: None,
    };
    sample_status_clock(status_clock, st.last_rx, first_stamp);

    while !shutdown.load(Ordering::Relaxed) {
        if let Err(why) = flush_outbound(
            port,
            cfg,
            seq,
            origin,
            shutdown,
            power_stop_pending,
            ch,
            &mut st,
            status_clock,
        ) {
            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return why;
        }
        match port.poll_read(1) {
            Ok(true) => match port.read_nonblock(&mut buf) {
                Ok(n) if n > 0 => {
                    for msg in dec.feed(&buf[..n]) {
                        if let WireMsg::Status(ref s) = msg {
                            let rx_now = elapsed_s(origin);
                            st.last_rx = rx_now;
                            sample_status_clock(status_clock, rx_now, s.status.now);
                            if !s.status.now.is_finite() || status_is_stale(status_clock, rx_now) {
                                // Do not publish an old snapshot as fresh or let it
                                // acknowledge progress. The caller stops and drops
                                // all queued work before reconnecting.
                                if st.driving
                                    || matches!(
                                        s.status.state,
                                        BoardState::On | BoardState::Enabling
                                    )
                                {
                                    let why = "STATUS too old to drive".to_string();
                                    fail_pending(&mut st.pending, &mut ch.event_tx, &why);
                                    return why;
                                }
                                continue;
                            }
                            st.driving = s.status.state == BoardState::On
                                || s.status.drives.contains(&DriveState::On);
                            maybe_resend_config(
                                port,
                                cfg,
                                cfg.expected_crc(),
                                s,
                                seq,
                                rx_now,
                                &mut st.last_cfg_sent,
                            );
                        }
                        handle_wire_msg(msg, cfg, ch, &mut st);
                    }
                }
                Ok(_) => {}
                Err(e) => {
                    let why = format!("read: {e}");
                    fail_pending(&mut st.pending, &mut ch.event_tx, &why);
                    return why;
                }
            },
            Ok(false) => {}
            Err(e) => {
                let why = format!("poll: {e}");
                fail_pending(&mut st.pending, &mut ch.event_tx, &why);
                return why;
            }
        }
        let now = elapsed_s(origin);
        expire_pending(&mut st.pending, now, &mut ch.event_tx);
        if st.resume_pending.is_some_and(|(seq, _)| !st.pending.contains_key(&seq)) {
            st.resume_pending = None;
        }
        if now - st.last_rx > cfg.link_timeout_s {
            let why = format!("STATUS silence > {:.0} ms", cfg.link_timeout_s * 1e3);
            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return why;
        }
    }
    "shutdown".to_string()
}

fn sample_status_clock(clock: &mut ClockModel, received: f64, stamp: f64) {
    if stamp < clock.now {
        *clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
    }
    clock.sample(received, stamp, None);
}

fn status_is_stale(clock: &ClockModel, now: f64) -> bool {
    let age = now - (clock.now + clock.up);
    !age.is_finite() || age >= MOTION_READ_MAX_AGE_S
}

#[allow(clippy::too_many_arguments)]
fn flush_outbound(
    port: &PortFd,
    cfg: &mut SerialConfig,
    seq: &mut u16,
    origin: Instant,
    shutdown: &AtomicBool,
    power_stop_pending: &AtomicBool,
    ch: &mut SerialChannels,
    st: &mut ConnState,
    status_clock: &ClockModel,
) -> Result<(), String> {
    let mut latest_target: Option<Target> = None;
    let mut stop_now = power_stop_pending.swap(false, Ordering::AcqRel);
    while let Ok(item) = ch.rt_rx.pop() {
        match item {
            RtToSerial::PowerStop => stop_now = true,
            RtToSerial::Target(target) => latest_target = Some(target),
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
    } else if let Some(target) = latest_target
        && !st.motion_held()
        && target.epoch == st.motion_epoch
    {
        if status_is_stale(status_clock, elapsed_s(origin)) {
            return Err("STATUS too old to drive".to_string());
        }
        let bytes = encode(&WireMsg::Target(target)).map_err(|e| e.0)?;
        port.write_all_bounded(&bytes, 80)
            .map_err(|e| format!("write TARGET: {e}"))?;
    }
    while let Ok(rpc) = ch.ipc_rx.pop() {
        if let IpcToSerial::Power {
            ipc_id,
            action: PowerAction::Enable,
            ..
        } = &rpc
            && status_is_stale(status_clock, elapsed_s(origin))
        {
            let _ = ch.event_tx.push(IpcEvent::Reply {
                id: *ipc_id,
                ok: false,
                text: "STATUS too old to enable; wait for fresh board reads".to_string(),
            });
            continue;
        }
        if let IpcToSerial::Diag { ipc_id, wait_s } = rpc {
            let (ok, text) = if st.driving {
                (
                    false,
                    "streaming: Release first (console is read with drives off)".to_string(),
                )
            } else {
                match read_diag_log(port, wait_s, origin, shutdown) {
                    Ok(t) => (true, t),
                    Err(e) => (false, e),
                }
            };
            st.last_rx = elapsed_s(origin);
            let _ = ch.event_tx.push(IpcEvent::Reply {
                id: ipc_id,
                ok,
                text,
            });
            continue;
        }
        *seq = seq.wrapping_add(1);
        let s = *seq;
        let (ipc_id, msg) = match rpc {
            IpcToSerial::ResumeMotion { ipc_id, epoch } => {
                if !st.quiet.is_some_and(|(seen, held, _)| held == 1 && seen == epoch)
                    || st.resume_pending.is_some()
                    || status_is_stale(status_clock, elapsed_s(origin))
                {
                    let _ = ch.event_tx.push(IpcEvent::Reply {
                        id: ipc_id,
                        ok: false,
                        text: "motion hold changed or board reads are too old; check status and issue a new motion".to_string(),
                    });
                    continue;
                }
                st.resume_pending = Some((s, epoch));
                (ipc_id, WireMsg::ResumeMotion { seq: s, epoch })
            }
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
                st.pending_origins.insert(s, turns);
                (ipc_id, WireMsg::Origin(OriginCmd { seq: s, turns }))
            }
            IpcToSerial::Config { ipc_id, cfg: patch } => {
                cfg.addr = patch.addr;
                cfg.sign = patch.sign;
                cfg.turns = patch.turns;
                cfg.current = patch.current;
                cfg.q_ref = patch.q_ref;
                st.last_cfg_sent = elapsed_s(origin);
                (
                    ipc_id,
                    WireMsg::Config(ConfigCmd {
                        seq: s,
                        addr: patch.addr,
                        sign: patch.sign,
                        turns: patch.turns,
                        current: patch.current,
                        q_ref: patch.q_ref,
                    }),
                )
            }
            IpcToSerial::Fan { ipc_id, level } => (ipc_id, WireMsg::Fan(FanCmd { seq: s, level })),
            IpcToSerial::Light { ipc_id, level } => {
                (ipc_id, WireMsg::Light(LightCmd { seq: s, level }))
            }
            IpcToSerial::Mpwr { ipc_id, level } => {
                (ipc_id, WireMsg::Mpwr(MpwrCmd { seq: s, level }))
            }
            IpcToSerial::Aux { ipc_id, text } => (ipc_id, WireMsg::Aux(AuxCmd { seq: s, text })),
            IpcToSerial::Diag { .. } => unreachable!(),
        };
        match encode(&msg) {
            Ok(bytes) => {
                port.write_all_bounded(&bytes, 80)
                    .map_err(|e| format!("write RPC: {e}"))?;
                st.pending
                    .insert(s, (ipc_id, elapsed_s(origin) + REPLY_TIMEOUT_S));
            }
            Err(e) => {
                if st.resume_pending.is_some_and(|(seq, _)| seq == s) {
                    st.resume_pending = None;
                }
                st.pending_origins.remove(&s);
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

#[cfg(test)]
mod freshness_tests {
    use super::*;

    #[test]
    fn motion_budget_matches_firmware() {
        let header = include_str!("../../../../firmware/g474/core/fw_cfg.h");
        let read_fresh = header
            .lines()
            .find_map(|line| line.strip_prefix("#define FW_READ_FRESH "))
            .and_then(|line| line.split_whitespace().next())
            .and_then(|value| value.parse::<f64>().ok());
        assert_eq!(read_fresh, Some(MOTION_READ_MAX_AGE_S));
    }

    #[test]
    fn age_includes_both_backlog_and_time_since_read() {
        let mut clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
        sample_status_clock(&mut clock, 0.0, 10.0);
        sample_status_clock(&mut clock, 0.09, 10.02);
        assert!(!status_is_stale(&clock, 0.09));
        assert!(status_is_stale(&clock, 0.13));
        sample_status_clock(&mut clock, 13.0, 10.03);
        assert!(status_is_stale(&clock, 13.0));
    }
}
