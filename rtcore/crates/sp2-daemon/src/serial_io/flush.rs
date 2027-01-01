use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Instant;

use sp2_core::AXES;
use sp2_core::clock::ClockModel;
use sp2_core::wire::*;

use crate::link_clock::LinkTime;
use crate::os_rt::elapsed_s;
use crate::protocol::IpcEvent;
use crate::serial_handshake::{adopt_reported, enable_refusal, read_diag_log};
use crate::serial_port::PortFd;
use crate::stop_owed::{self, StopEnd, StopOwed, StopSignal};

use super::REPLY_TIMEOUT_S;
use super::session::{ConnState, ReplyTo, stop_written};
use super::status_clock::stale_why;
use super::{
    IpcToSerial, RtToSerial, SerialChannels, SerialConfig, drain_offline, refuse_rpc, take_local,
};

/// An Enable waiting for its connection's status-clock anchor, and the `elapsed_s` second it is refused at.
pub(crate) type HeldEnable = Option<(IpcToSerial, f64)>;

pub(super) const UNANCHORED_ENABLE: &str = "no STATUS of this connection on a readable link clock yet; the link clock (the emulator's clock file) must be readable first";

#[allow(clippy::too_many_arguments)]
pub(super) fn flush_outbound(
    port: &PortFd,
    dec: &mut Decoder,
    cfg: &mut SerialConfig,
    seq: &mut u16,
    origin: Instant,
    shutdown: &AtomicBool,
    power_stop_pending: &AtomicU64,
    ch: &mut SerialChannels,
    st: &mut ConnState,
    status_clock: &ClockModel,
    anchored: bool,
    held: &mut HeldEnable,
    link: &mut LinkTime,
    stop: &mut StopOwed,
) -> Result<(), String> {
    let mut latest_target: Option<(f64, [f64; AXES])> = None;
    let mut requested = StopSignal::from_word(power_stop_pending.swap(0, Ordering::AcqRel));
    let mut targets: u64 = 0;
    while let Ok(item) = ch.rt_rx.pop() {
        match item {
            // The latch and the ring carry the same stop: the latch's cause, raised first, names it.
            RtToSerial::PowerStop(signal) => requested = requested.or(Some(signal)),
            RtToSerial::Target { tag_s, q } => {
                targets += 1;
                latest_target = Some((tag_s, q));
            }
        }
    }
    // Only a pass's newest TARGET can be written: the ones it replaced are dropped (#1325). The newest is counted below, sent or dropped.
    ch.stats.dropped(targets.saturating_sub(1));
    if let Some(signal) = requested {
        stop.raise_signal(signal);
    }
    if let Some(signal) = stop.due_signal() {
        ch.stats.dropped(u64::from(latest_target.is_some())); // (the stop goes out in its place)
        // Its outcome goes to the host (#1303): not written now, or the board's reply to it, or no reply (`ReplyTo::Stop`).
        let failed = |ch: &mut SerialChannels, why: String| {
            let _ = ch.event_tx.push(stop_owed::signal_outcome(
                signal,
                StopEnd::Failed,
                why.clone(),
            ));
            why
        };
        *seq = seq.wrapping_add(1);
        let bytes = encode(&WireMsg::Power(PowerCmd {
            seq: *seq,
            action: PowerAction::Stop,
            leg: None,
        }))
        .map_err(|e| failed(ch, e.0))?;
        port.write_resync_frame(&bytes, 80)
            .map_err(|e| failed(ch, format!("write stop: {e}")))?;
        st.pending.insert(
            *seq,
            (ReplyTo::Stop(signal), elapsed_s(origin) + REPLY_TIMEOUT_S),
        );
        stop_written(st, stop);
        // Reject any queued IPC RPCs (e.g. stale Power(enable)) so they cannot override stop.
        drain_offline(ch, cfg, "superseded by emergency stop");
        // An accepted Enable written after the stop would supersede it (serial_handshake.rs).
        if let Some((rpc, _)) = held.take() {
            refuse_rpc(ch, &rpc, "superseded by emergency stop");
        }
        return Ok(());
    } else if let Some((tag_s, q)) = latest_target.filter(|_| st.held.is_none() && anchored) {
        // (While the board holds after a host silence it refuses every TARGET until a MOTION, SC3 #1199: none is written.)
        let link_now = link.now();
        if let Some(why) = stale_why(status_clock, link_now, "drive") {
            ch.stats.dropped(1);
            return Err(why);
        }
        let bytes = encode(&WireMsg::Target(Target { tag_s, q })).map_err(|e| {
            ch.stats.dropped(1);
            e.0
        })?;
        port.write_all_bounded(&bytes, 80).map_err(|e| {
            ch.stats.dropped(1);
            format!("write TARGET: {e}")
        })?;
        ch.stats.sent();
        // (on link time, finite here: a NaN link time reads stale above. The board counts the host's silence on its own clock: #1499)
        ch.target.written(link_now);
    } else if latest_target.is_some() {
        ch.stats.dropped(1);
    }
    // An unanchored Enable waits in `held`: judged on the previous connection's model, a board rebooted during the outage could be enabled
    // on a pre-reboot STATUS; judged on an empty model, it is refused although the board is talking. Only the Enable waits, so Stop and
    // Release are never held up.
    let mut next = match held.take() {
        Some((rpc, _)) if anchored => Some(rpc),
        Some((rpc, deadline)) if elapsed_s(origin) >= deadline => {
            refuse_rpc(ch, &rpc, UNANCHORED_ENABLE);
            None
        }
        kept => {
            *held = kept;
            None
        }
    };
    while let Some(rpc) = next.take().or_else(|| ch.ipc_rx.pop().ok()) {
        if !anchored
            && matches!(
                rpc,
                IpcToSerial::Power {
                    action: PowerAction::Enable,
                    ..
                }
            )
        {
            if held.is_none() {
                *held = Some((rpc, elapsed_s(origin) + REPLY_TIMEOUT_S));
            } else {
                refuse_rpc(
                    ch,
                    &rpc,
                    "another Enable is waiting for the status clock's anchor",
                );
            }
            continue;
        }
        // A later command is the client's last word: the earlier Enable must not take effect after it.
        if let Some((earlier, _)) = held.take() {
            refuse_rpc(ch, &earlier, "superseded by a later command");
        }
        if let IpcToSerial::Power {
            ipc_id,
            action: PowerAction::Enable,
            ..
        } = &rpc
        {
            let now = link.now();
            let why = match stale_why(status_clock, now, "enable") {
                // (the advice names what to fix: an old STATUS waits for the board; an unreadable clock is the emulator's clock file)
                Some(why) if now.is_finite() => Some(format!("{why}; wait for fresh board reads")),
                Some(why) => Some(format!(
                    "{why}; the link clock (the emulator's clock file) must be readable first"
                )),
                None => enable_refusal(cfg, st.board_cfg),
            };
            if let Some(text) = why {
                let _ = ch.event_tx.push(IpcEvent::Reply {
                    id: *ipc_id,
                    ok: false,
                    text,
                });
                continue;
            }
        }
        let Some(rpc) = take_local(ch, cfg, rpc) else {
            continue;
        };
        if let IpcToSerial::Adopt { ipc_id, cfg: patch } = rpc {
            let (ok, text) = match adopt_reported(cfg, st.board_cfg, patch) {
                Ok(crc) => (
                    true,
                    format!("adopted config {crc:#010x}: the board holds it"),
                ),
                Err(why) => (false, why),
            };
            let _ = ch.event_tx.push(IpcEvent::Reply {
                id: ipc_id,
                ok,
                text,
            });
            continue;
        }
        if let IpcToSerial::ResumeMotion { ipc_id } = &rpc
            && st.held.is_none()
        {
            let _ = ch.event_tx.push(IpcEvent::Reply {
                id: *ipc_id,
                ok: true,
                text: "no host-silence hold to end".to_string(),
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
                match read_diag_log(port, wait_s, origin, shutdown, dec, cfg, ch, st, stop, link) {
                    Ok(t) => (true, t),
                    Err(e) => (false, e),
                }
            };
            st.last_rx = link.status_s(); // (the console read took the port: its time is no silence)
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
            IpcToSerial::ResumeMotion { ipc_id } => {
                st.pending_motion = Some(s);
                let epoch = st.held.unwrap_or_default();
                (ipc_id, WireMsg::Motion(MotionCmd { seq: s, epoch }))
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
            IpcToSerial::Diag { .. }
            | IpcToSerial::Adopt { .. }
            | IpcToSerial::Adoptable { .. }
            | IpcToSerial::QRef { .. } => {
                unreachable!()
            }
        };
        match encode(&msg) {
            Ok(bytes) => {
                port.write_all_bounded(&bytes, 80)
                    .map_err(|e| format!("write RPC: {e}"))?;
                // A host power command other than Stop: its accepted reply supersedes an owed stop (#1425).
                if let WireMsg::Power(p) = &msg
                    && p.action != PowerAction::Stop
                {
                    st.power_seqs.insert(s);
                }
                // An Enable's processing shows in a later STATUS's ack (`enables_acked`, #984, #1325).
                if let WireMsg::Power(p) = &msg
                    && p.action == PowerAction::Enable
                {
                    st.enable_seq = Some(s);
                }
                st.pending.insert(
                    s,
                    (ReplyTo::Client(ipc_id), elapsed_s(origin) + REPLY_TIMEOUT_S),
                );
            }
            Err(e) => {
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
