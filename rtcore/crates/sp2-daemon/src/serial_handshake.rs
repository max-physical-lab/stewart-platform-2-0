//! G474 link handshake (`host/link/linksup.py _handshake`).

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use sp2_core::engine::StatusSnapshot;
use sp2_core::wire::*;

use crate::os_rt::elapsed_s;
use crate::serial_io::{SerialConfig, to_snapshot};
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
    if latest.cfg != want_crc {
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
    if s.cfg != want_crc && can_cfg && now - *last_cfg_sent > 1.0 {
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
