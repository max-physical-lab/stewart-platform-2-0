//! The client requests answered without the board: refused while no frame can be written, or changing only what the daemon holds.

use sp2_core::AXES;
use sp2_core::wire::qref_max;

use crate::protocol::IpcEvent;

use super::{IpcToSerial, RtToSerial, SerialChannels, SerialConfig};

pub(super) fn refuse_rpc(ch: &mut SerialChannels, rpc: &IpcToSerial, why: &str) {
    let _ = ch.event_tx.push(IpcEvent::Reply {
        id: ipc_id_of(rpc),
        ok: false,
        text: format!("refused: {why}"),
    });
}

pub(super) fn ipc_id_of(rpc: &IpcToSerial) -> u64 {
    match rpc {
        IpcToSerial::Power { ipc_id, .. }
        | IpcToSerial::ResumeMotion { ipc_id }
        | IpcToSerial::Origin { ipc_id, .. }
        | IpcToSerial::Config { ipc_id, .. }
        | IpcToSerial::Adopt { ipc_id, .. }
        | IpcToSerial::Adoptable { ipc_id, .. }
        | IpcToSerial::QRef { ipc_id, .. }
        | IpcToSerial::Diag { ipc_id, .. }
        | IpcToSerial::Fan { ipc_id, .. }
        | IpcToSerial::Light { ipc_id, .. }
        | IpcToSerial::Mpwr { ipc_id, .. }
        | IpcToSerial::Aux { ipc_id, .. } => *ipc_id,
    }
}

/// Answers what the IPC ring holds while no frame can be written: a command that needs the board is refused with `why`; a
/// daemon-local verb is taken, because it writes nothing to the board (`take_local`). Refusing `adoptable` left a host that
/// cleared the set during an outage with an error and the daemon holding the old set, so the reconnect's handshake still held
/// back the CONFIG that would configure the board (#1466); a refused `q_ref` would leave that handshake's CONFIG an old reference (#1513).
pub(crate) fn drain_offline(ch: &mut SerialChannels, cfg: &mut SerialConfig, why: &str) {
    let mut targets = 0;
    while let Ok(item) = ch.rt_rx.pop() {
        targets += u64::from(matches!(item, RtToSerial::Target { .. }));
    }
    ch.stats.dropped(targets);
    while let Ok(rpc) = ch.ipc_rx.pop() {
        let Some(rpc) = take_local(ch, cfg, rpc) else {
            continue;
        };
        let _ = ch.event_tx.push(IpcEvent::Reply {
            id: ipc_id_of(&rpc),
            ok: false,
            text: format!("refused: {why}"),
        });
    }
}

/// The daemon's `adoptable` set replaced and the reply sent (#1348). The one owner of that verb: a connected flush and an offline
/// drain both end here. A set that arrives during the reconnect backoff or the handshake takes effect after the handshake has judged the
/// board under the old one; the reply is ok all the same, and the connected reconcile (`serial_handshake.rs`) re-sends CONFIG once the
/// board's CRC is neither the expected one nor adoptable, so the board is brought to the new set a step later.
/// The daemon-local verbs, taken connected or not (a connected flush and an offline drain both end here): they change only what the
/// daemon holds. -> the command back when it is not one of them.
pub(super) fn take_local(
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
    rpc: IpcToSerial,
) -> Option<IpcToSerial> {
    match rpc {
        IpcToSerial::Adoptable { ipc_id, crcs } => set_adoptable(ch, cfg, ipc_id, crcs),
        IpcToSerial::QRef { ipc_id, q_ref } => set_q_ref(ch, cfg, ipc_id, q_ref),
        other => return Some(other),
    }
    None
}

/// The reference every CONFIG the daemon writes carries replaced and the reply sent (#1513): the handshake's CONFIG and a resend after
/// a G474 reboot name it, so the board picks each leg's whole turn nearest where the host last saw it (firmware fw_turn.c). The host's
/// keeper owns it; nothing here derives it from the board's reads, which after a relabel are a whole turn off. One the CONFIG cannot
/// carry (a non-finite angle, or beyond QREF_MAX) is refused and the old one kept: a stored one would fail every CONFIG's encode.
fn set_q_ref(
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
    ipc_id: u64,
    q_ref: [Option<f32>; AXES],
) {
    let bad = q_ref
        .iter()
        .enumerate()
        .find(|(i, v)| v.is_some_and(|v| !v.is_finite() || f64::from(v).abs() > qref_max(*i)));
    let (ok, text) = if let Some((i, _)) = bad {
        (
            false,
            format!(
                "q_ref: each entry null or finite within +-{:.3} rad",
                qref_max(i)
            ),
        )
    } else {
        cfg.q_ref = Some(q_ref);
        (
            true,
            format!("q_ref: {} leg(s)", q_ref.iter().flatten().count()),
        )
    };
    let _ = ch.event_tx.push(IpcEvent::Reply {
        id: ipc_id,
        ok,
        text,
    });
}

fn set_adoptable(ch: &mut SerialChannels, cfg: &mut SerialConfig, ipc_id: u64, crcs: Vec<u32>) {
    let text = format!("adoptable: {} config CRC(s)", crcs.len());
    cfg.adoptable = crcs;
    let _ = ch.event_tx.push(IpcEvent::Reply {
        id: ipc_id,
        ok: true,
        text,
    });
}
