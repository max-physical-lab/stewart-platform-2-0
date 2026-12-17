//! G474 link handshake (`host/link/linksup.py _handshake`).

use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use rtrb::Producer;
use sp2_core::LEGS;
use sp2_core::engine::StatusSnapshot;
use sp2_core::wire::*;

use crate::os_rt::elapsed_s;
use crate::protocol::IpcEvent;
use crate::serial_io::{SerialChannels, SerialConfig, SerialToRt, to_snapshot};
use crate::serial_port::PortFd;

const CONNECT_TIMEOUT_S: f64 = 3.0;
const REPLY_TIMEOUT_S: f64 = 0.5;
const MPWR_QUERY: u8 = 0xFF;

pub fn handshake(
    port: &PortFd,
    cfg: &SerialConfig,
    dec: &mut Decoder,
    seq: &mut u16,
    origin: Instant,
    shutdown: &AtomicBool,
) -> Result<(StatusSnapshot, Option<bool>), String> {
    let first = wait_for_status(port, dec, origin, CONNECT_TIMEOUT_S, shutdown)?;
    if let Some(want_fw) = cfg.expected_fw
        && first.fw != want_fw
    {
        return Err(format!(
            "firmware {:#010x} != expected {want_fw:#010x}",
            first.fw
        ));
    }
    let want_crc = cfg.expected_crc();
    let mut latest = first;
    let mut mpwr_on: Option<bool> = None;
    if latest.cfg != want_crc && !cfg.adoptable.contains(&latest.cfg) {
        let mut dark = false;
        if latest.cfg == 0 && latest.board_state == BoardState::Fault && latest.all_drives_off() {
            // Confirm motor supply is actually off via MPWR_QUERY before accepting dark boot.
            *seq = seq.wrapping_add(1);
            if let Ok(bytes) = encode(&WireMsg::Mpwr(MpwrCmd {
                seq: *seq,
                level: MPWR_QUERY,
            })) && port.write_all_bounded(&bytes, 100).is_ok()
                && let Ok(ms) = wait_for_mpwr(port, dec, *seq, origin, REPLY_TIMEOUT_S, shutdown)
            {
                mpwr_on = Some(ms.on);
                dark = !ms.on;
            }
        }
        if !dark {
            let can_cfg = matches!(latest.board_state, BoardState::Off | BoardState::Booting)
                && !latest.drives.contains(&DriveState::On);
            if !can_cfg {
                return Err(format!(
                    "refused CONFIG while {:?} with foreign cfg {:#010x}",
                    latest.board_state, latest.cfg
                ));
            }
            *seq = seq.wrapping_add(1);
            let cmd = WireMsg::Config(ConfigCmd {
                seq: *seq,
                addr: cfg.addr,
                sign: cfg.sign,
                turns: cfg.turns,
                current: cfg.current,
                q_ref: cfg.q_ref,
            });
            let bytes = encode(&cmd).map_err(|e| e.0)?;
            port.write_all_bounded(&bytes, 100)
                .map_err(|e| format!("write CONFIG: {e}"))?;
            let rep = wait_for_reply(port, dec, *seq, origin, REPLY_TIMEOUT_S, shutdown)?;
            if !rep.ok {
                return Err(format!("CONFIG refused: {}", rep.text));
            }
            latest =
                wait_for_status_matching(port, dec, origin, CONNECT_TIMEOUT_S, shutdown, |s| {
                    s.cfg == want_crc
                })?;
        }
    }

    let need_stop = matches!(latest.board_state, BoardState::On | BoardState::Enabling)
        || (latest.board_state == BoardState::Booting && latest.drives.contains(&DriveState::On));
    if need_stop {
        let was_booting = latest.board_state == BoardState::Booting;
        *seq = seq.wrapping_add(1);
        let bytes = encode(&WireMsg::Power(PowerCmd {
            seq: *seq,
            action: PowerAction::Stop,
            leg: None,
        }))
        .map_err(|e| e.0)?;
        port.write_resync_frame(&bytes, 100)
            .map_err(|e| format!("write startup stop: {e}"))?;
        let rep = wait_for_reply(port, dec, *seq, origin, REPLY_TIMEOUT_S, shutdown)?;
        if !rep.ok && !was_booting {
            return Err(format!("startup stop refused: {}", rep.text));
        }
        latest = wait_for_status_matching(port, dec, origin, CONNECT_TIMEOUT_S, shutdown, |s| {
            s.board_state != BoardState::On
        })?;
    }
    Ok((latest, mpwr_on))
}

/// Non-blocking post-handshake `CONFIG` supervision (mirrors `linkcore.py` after a dark boot).
pub fn maybe_resend_config(
    port: &PortFd,
    cfg: &SerialConfig,
    want_crc: u32,
    s: &StatusMsg,
    seq: &mut u16,
    now: f64,
    last_cfg_sent: &mut f64,
) {
    let can_cfg = matches!(s.status.state, BoardState::Off | BoardState::Booting)
        && (!s.status.drives.contains(&DriveState::On) || s.cfg == 0);
    if s.cfg != want_crc && !cfg.adoptable.contains(&s.cfg) && can_cfg && now - *last_cfg_sent > 1.0
    {
        *seq = seq.wrapping_add(1);
        let cmd = WireMsg::Config(ConfigCmd {
            seq: *seq,
            addr: cfg.addr,
            sign: cfg.sign,
            turns: cfg.turns,
            current: cfg.current,
            q_ref: cfg.q_ref,
        });
        if let Ok(bytes) = encode(&cmd) {
            let _ = port.write_all_bounded(&bytes, 80);
            *last_cfg_sent = now;
        }
    }
}

fn wait_for_status(
    port: &PortFd,
    dec: &mut Decoder,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
) -> Result<StatusSnapshot, String> {
    wait_for_status_matching(port, dec, origin, timeout_s, shutdown, |_| true)
}

fn wait_for_status_matching(
    port: &PortFd,
    dec: &mut Decoder,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    pred: impl Fn(&StatusSnapshot) -> bool,
) -> Result<StatusSnapshot, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        if port.poll_read(10).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            for msg in dec.feed(&buf[..n]) {
                if let WireMsg::Status(s) = msg {
                    let snap = to_snapshot(&s);
                    if pred(&snap) {
                        return Ok(snap);
                    }
                }
            }
        }
    }
    Err("no matching STATUS received before handshake timeout".to_string())
}

fn wait_for_reply(
    port: &PortFd,
    dec: &mut Decoder,
    want_seq: u16,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
) -> Result<Reply, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        if port.poll_read(10).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            for msg in dec.feed(&buf[..n]) {
                if let WireMsg::Reply(r) = msg
                    && r.seq == want_seq
                {
                    return Ok(r);
                }
            }
        }
    }
    Err(format!("no REPLY for seq {want_seq} within {timeout_s} s"))
}

fn wait_for_mpwr(
    port: &PortFd,
    dec: &mut Decoder,
    want_seq: u16,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
) -> Result<MpwrState, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        if port.poll_read(10).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            for msg in dec.feed(&buf[..n]) {
                if let WireMsg::MpwrState(m) = msg
                    && m.seq == want_seq
                {
                    return Ok(m);
                }
            }
        }
    }
    Err(format!("no MPWR_STATE for seq {want_seq}"))
}

/// Read G474 console text via `LOG!\n` (mirrors `host/machine/realdiag.py`).
pub fn read_diag_log(
    port: &PortFd,
    wait_s: f64,
    origin: Instant,
    shutdown: &AtomicBool,
) -> Result<String, String> {
    let wait = wait_s.clamp(0.05, 5.0);
    port.write_all_bounded(b"LOG!\n", 80)
        .map_err(|e| format!("write LOG!: {e}"))?;
    let mut raw: Vec<u8> = Vec::with_capacity(4096);
    let mut buf = [0u8; 2048];
    let deadline = elapsed_s(origin) + wait;
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        if port.poll_read(20).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            if n > 0 {
                raw.extend_from_slice(&buf[..n]);
                if raw.windows(8).any(|w| w == b"LOG end\n") {
                    break;
                }
            }
        }
    }
    Ok(extract_diag_text(&raw))
}

fn extract_diag_text(raw: &[u8]) -> String {
    let mut out = Vec::new();
    for chunk in raw.split(|&b| b == 0) {
        let start = chunk.len().saturating_sub(512);
        let mut text_end = chunk.len();
        for i in start..chunk.len() {
            if decode(&chunk[i..]).is_ok() {
                text_end = i;
                break;
            }
        }
        out.extend_from_slice(&chunk[..text_end]);
    }
    if let Some(pos) = out.windows(8).position(|w| w == b"LOG end\n") {
        out.truncate(pos + 8);
    }
    String::from_utf8_lossy(&out).into_owned()
}

pub(crate) struct ConnState {
    pub pending: HashMap<u16, (u64, f64)>,
    pub pending_origins: HashMap<u16, [i16; LEGS]>,
    pub last_rx: f64,
    pub last_cfg_sent: f64,
    pub driving: bool,
    pub last_fault: Option<String>,
    pub quiet: Option<(u32, u8, u16)>,
    pub motion_epoch: u32,
    pub resume_pending: Option<(u16, u32)>,
}

impl ConnState {
    pub fn motion_held(&self) -> bool {
        self.quiet.is_some_and(|(_, held, _)| held == 1)
    }

    fn observe_hold(&mut self, quiet: (u32, u8, u16), ch: &mut SerialChannels) {
        if self.quiet != Some(quiet) {
            let (epoch, held, longest_ms) = quiet;
            if held == 0 && self.quiet.is_none() {
                // Startup already stopped an ON board. Keep the epoch of any
                // previously authorized motion, without replaying its targets.
                self.motion_epoch = epoch;
            }
            self.quiet = Some(quiet);
            let _ = ch.event_tx.push(IpcEvent::MotionHold { epoch, held: held == 1, longest_ms });
        }
    }
}

pub(crate) fn handle_wire_msg(
    msg: WireMsg,
    cfg: &mut SerialConfig,
    ch: &mut SerialChannels,
    st: &mut ConnState,
) {
    match msg {
        WireMsg::Status(s) => {
            if s.status.fault != st.last_fault {
                st.last_fault = s.status.fault.clone();
                let _ = ch.event_tx.push(IpcEvent::BoardFault {
                    fault: s.status.fault.clone(),
                });
            }
            let _ = ch.rt_tx.push(SerialToRt {
                link_up: true,
                status: Some(to_snapshot(&s)),
                motion_epoch: st.motion_epoch,
                motion_held: st.motion_held(),
            });
        }
        WireMsg::Health(h) => {
            if let Some(quiet) = h.quiet {
                st.observe_hold(quiet, ch);
            }
            if let Some(m) = h.mpwr {
                let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            }
        }
        WireMsg::Reply(r) => {
            if let Some((_, epoch)) = st.resume_pending.filter(|(seq, _)| *seq == r.seq) {
                st.resume_pending = None;
                if r.ok && st.quiet.is_some_and(|(current, _, _)| current == epoch) {
                    st.motion_epoch = epoch;
                    st.observe_hold((epoch, 0, st.quiet.map_or(0, |(_, _, ms)| ms)), ch);
                }
            }
            if let Some(turns) = st.pending_origins.remove(&r.seq)
                && r.ok
            {
                for (dst, src) in cfg.turns.iter_mut().zip(turns) {
                    if src != NO_TURN {
                        *dst = src;
                    }
                }
            }
            if let Some((ipc_id, _)) = st.pending.remove(&r.seq) {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: ipc_id,
                    ok: r.ok,
                    text: r.text,
                });
            }
        }
        WireMsg::FanState(f) => {
            if let Some((ipc_id, _)) = st.pending.remove(&f.seq) {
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
            if let Some((ipc_id, _)) = st.pending.remove(&l.seq) {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: ipc_id,
                    ok: true,
                    text: format!("level={}", l.level),
                });
            }
        }
        WireMsg::MpwrState(m) => {
            let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            if let Some((ipc_id, _)) = st.pending.remove(&m.seq) {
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

pub(crate) fn expire_pending(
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

pub(crate) fn fail_pending(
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
