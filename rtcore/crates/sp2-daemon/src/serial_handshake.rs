//! G474 link handshake (`host/link/linksup.py _handshake`).

use std::collections::HashMap;

use sp2_core::wire::*;

use crate::protocol::{ConfigPatch, IpcEvent};
use crate::serial_io::SerialConfig;
use crate::serial_io::session::ReplyTo;
use crate::serial_port::PortFd;

mod connect;
mod console;
mod probe;

pub use connect::handshake;
pub(crate) use console::read_diag_log;
pub use probe::ProbeSeqs;

const CONNECT_TIMEOUT_S: f64 = 3.0;
pub(crate) const REPLY_TIMEOUT_S: f64 = 0.5;
/// s between steady CONFIGs to a G474 that reset (`host/link/linkcore.py` CONFIG_RESEND).
const CONFIG_RESEND_S: f64 = 0.2;
const MPWR_QUERY: u8 = 0xFF;

/// Whether a steady CONFIG goes to the board now: it holds another config than the expected one (not an adoptable one), and it is off or
/// booting with no drive on, or holds none at all (a dark start: no wiring under the drives' power-up). Never under power: a board on,
/// enabling, stopped or in fault, or booting with drives it found on, keeps the config it holds and is sent nothing (the Python link's
/// `config_mismatch_powered`, host/link/linkcore.py; Enable is refused with both CRCs, `enable_refusal`). Not sooner than CONFIG_RESEND_S
/// after the last one.
fn config_due(
    cfg: &SerialConfig,
    want_crc: u32,
    s: &StatusMsg,
    now: f64,
    last_cfg_sent: f64,
) -> bool {
    let can_cfg = matches!(s.status.state, BoardState::Off | BoardState::Booting)
        && (!s.status.drives.contains(&DriveState::On) || s.cfg == 0);
    s.cfg != want_crc
        && !cfg.adoptable.contains(&s.cfg)
        && can_cfg
        && now - last_cfg_sent > CONFIG_RESEND_S
}

/// Non-blocking post-handshake `CONFIG` supervision (mirrors `linkcore.py` after a dark boot). It runs on every status, fresh
/// or stale: `linkcore.py` never gates it on freshness. Each CONFIG it writes is registered as `ReplyTo::Steady`, so its
/// outcome is reported as `config_reply`. A write that fails is returned at once, to be reported.
#[allow(clippy::too_many_arguments)]
pub fn maybe_resend_config(
    port: &PortFd,
    cfg: &SerialConfig,
    want_crc: u32,
    s: &StatusMsg,
    seq: &mut u16,
    now: f64,
    last_cfg_sent: &mut f64,
    pending: &mut HashMap<u16, (ReplyTo, f64)>,
) -> Option<IpcEvent> {
    if !config_due(cfg, want_crc, s, now, *last_cfg_sent) {
        return None;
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
    *last_cfg_sent = now;
    let bytes = match encode(&cmd) {
        Ok(bytes) => bytes,
        Err(e) => {
            return Some(IpcEvent::ConfigReply {
                seq: *seq,
                ok: false,
                text: format!("not encoded: {}", e.0),
            });
        }
    };
    match port.write_all_bounded(&bytes, 80) {
        Ok(()) => {
            pending.insert(*seq, (ReplyTo::Steady, now + REPLY_TIMEOUT_S));
            None
        }
        Err(e) => Some(IpcEvent::ConfigReply {
            seq: *seq,
            ok: false,
            text: format!("not written: {e}"),
        }),
    }
}

/// `adopt` (#1331): the board already holds `patch` (an ORIGIN it applied before the host could write it down), so the daemon takes the
/// patch as its expected config, whole (addr, sign, turns, current, q_ref), and writes no frame: the firmware refuses a CONFIG unless OFF or
/// BOOTING (firmware/g474/core/fw_config.c), and the board needs none. It is the only path that sets the expectation without a write. From
/// then on `maybe_resend_config` restores the adopted config, not the old one, if the board loses it. -> the adopted CRC; Err (the reason,
/// nothing changed) unless the board's latest STATUS reports the patch's CRC.
pub(crate) fn adopt_reported(
    cfg: &mut SerialConfig,
    board_cfg: Option<u32>,
    patch: ConfigPatch,
) -> Result<u32, String> {
    let want = config_crc(&patch.addr, &patch.sign, &patch.turns, &patch.current);
    match board_cfg {
        None => Err(format!(
            "adopt refused: no STATUS from the board yet, so the config it holds is unknown (adopt wants {want:#010x})"
        )),
        Some(board) if board != want => Err(format!(
            "adopt refused: the board reports config {board:#010x}, not {want:#010x}; nothing changed"
        )),
        Some(_) => {
            cfg.addr = patch.addr;
            cfg.sign = patch.sign;
            cfg.turns = patch.turns;
            cfg.current = patch.current;
            cfg.q_ref = patch.q_ref;
            Ok(want)
        }
    }
}

/// Enable is refused unless the board reports the config the daemon expects (#1348): any other CRC means the G474's whole turns are not
/// the calibration's (an ORIGIN it applied that no one adopted, a lost ORIGIN reply, or a foreign config), and Enable would drive on
/// them. The Python runner refuses while an ORIGIN is owed (host/machine/machine.py enable_refusal); here the daemon owns the check, so
/// every client is held to it. An adoptable CRC is not enough: it only keeps the daemon from writing over the board until reconcile
/// adopts it (`adopt_reported`, which makes it the expected config) or clears it. -> the reason; None: Enable may go.
pub(crate) fn enable_refusal(cfg: &SerialConfig, board_cfg: Option<u32>) -> Option<String> {
    let want = cfg.expected_crc();
    match board_cfg {
        Some(board) if board == want => None,
        Some(board) => Some(format!(
            "enable refused: the board reports config {board:#010x}, not the expected {want:#010x}: its whole turns are not the \
             calibration's (an ORIGIN not adopted, or a foreign config); adopt it or let the daemon configure the board first"
        )),
        None => Some(format!(
            "enable refused: no STATUS from the board yet, so its config is unknown (expected {want:#010x})"
        )),
    }
}

#[cfg(test)]
pub(crate) mod tests {
    #![allow(clippy::expect_used)]
    use super::*;
    use sp2_core::AXES;

    pub(crate) fn serial(turns: [i16; AXES]) -> SerialConfig {
        SerialConfig {
            device: String::new(),
            expected_fw: None,
            addr: std::array::from_fn(|i| i as u8 + 1),
            sign: std::array::from_fn(|i| if i % 2 == 0 { 1 } else { -1 }),
            turns,
            current: [3000; AXES],
            q_ref: None,
            adoptable: Vec::new(),
            link_timeout_s: 0.3,
        }
    }

    fn patch(turns: [i16; AXES]) -> ConfigPatch {
        let SerialConfig {
            addr,
            sign,
            current,
            ..
        } = serial(turns);
        let mut q_ref = [None; AXES];
        (q_ref[0], q_ref[AXES - 1]) = (Some(0.5), Some(-0.25));
        ConfigPatch {
            addr,
            sign,
            turns,
            current,
            q_ref: Some(q_ref),
        }
    }

    pub(crate) fn board(state: BoardState, drive: DriveState, cfg: u32) -> StatusMsg {
        StatusMsg {
            seq: 1,
            status: Status {
                t: [0.0; AXES],
                q: [0.0; AXES],
                state,
                drives: [drive; AXES],
                fault: None,
                clearable: false,
                now: 1.0,
                off: 0.0,
                back_mask: None,
            },
            fw: 1,
            cfg,
            tgt: 0,
            ack: 0,
            qok: QOK_ALL,
        }
    }

    /// #1303 (log:config_mismatch_powered): a board holding a foreign config under power is never sent a CONFIG, however long it holds it;
    /// off with its drives off, or holding none (a dark start), it is, once CONFIG_RESEND_S has passed; the expected or an adoptable
    /// config is never resent.
    #[test]
    fn a_steady_config_never_goes_to_a_board_under_power() {
        let mut cfg = serial(OLD);
        let want = cfg.expected_crc();
        let foreign = want ^ 0x5A5A_5A5A;
        let late = 10.0 * CONFIG_RESEND_S;
        let due = |cfg: &SerialConfig, state, drive, crc, now| {
            config_due(cfg, want, &board(state, drive, crc), now, 0.0)
        };
        for state in [
            BoardState::On,
            BoardState::Enabling,
            BoardState::Stopped,
            BoardState::Fault,
        ] {
            assert!(
                !due(&cfg, state, DriveState::On, foreign, late),
                "{state:?}"
            );
        }
        assert!(!due(
            &cfg,
            BoardState::Booting,
            DriveState::On,
            foreign,
            late
        )); // (drives it found on)
        assert!(due(&cfg, BoardState::Booting, DriveState::On, 0, late)); // (a dark start holds none)
        assert!(due(&cfg, BoardState::Off, DriveState::Off, foreign, late));
        assert!(!due(
            &cfg,
            BoardState::Off,
            DriveState::Off,
            foreign,
            CONFIG_RESEND_S
        ));
        assert!(!due(&cfg, BoardState::Off, DriveState::Off, want, late));
        cfg.adoptable.push(foreign);
        assert!(!due(&cfg, BoardState::Off, DriveState::Off, foreign, late));
    }

    /// Whole turns per axis, `last` on the last one.
    const fn turns(last: i16) -> [i16; AXES] {
        let (all, mut out, mut i) = ([0, 1, -2, 3, 0, 5], [0; AXES], 0);
        while i < AXES {
            out[i] = all[i];
            i += 1;
        }
        out[AXES - 1] = last;
        out
    }

    const OLD: [i16; AXES] = turns(5);
    const NEW: [i16; AXES] = turns(6);

    /// #1331: the board reports the patch's CRC, so the daemon expects the patch whole (turns, q_ref and all); nothing is written.
    #[test]
    fn adopt_takes_the_patch_the_board_reports_as_the_expected_config() {
        let mut cfg = serial(OLD);
        let want = serial(NEW).expected_crc();
        assert_eq!(adopt_reported(&mut cfg, Some(want), patch(NEW)), Ok(want));
        assert_eq!(cfg.expected_crc(), want);
        assert_eq!(cfg.turns, NEW);
        assert_eq!(cfg.q_ref, patch(NEW).q_ref);
    }

    /// #1331: a board reporting another CRC, or none yet, refuses the adopt with the reason and leaves the expected config as it was.
    #[test]
    fn adopt_refuses_a_patch_the_board_does_not_report_and_changes_nothing() {
        let mut cfg = serial(OLD);
        let old = cfg.expected_crc();
        let want = serial(NEW).expected_crc();
        let why =
            adopt_reported(&mut cfg, Some(old), patch(NEW)).expect_err("a mismatch is refused");
        assert!(
            why.contains(&format!("{old:#010x}")) && why.contains(&format!("{want:#010x}")),
            "{why}"
        );
        let why = adopt_reported(&mut cfg, None, patch(NEW)).expect_err("no STATUS yet is refused");
        assert!(why.contains("no STATUS"), "{why}");
        assert_eq!(cfg.expected_crc(), old);
        assert_eq!((cfg.turns, cfg.q_ref), (OLD, None));
    }

    /// #1348: Enable goes only on the expected config; a pending (adoptable) or foreign CRC, or none yet, is refused with both CRCs.
    #[test]
    fn enable_is_refused_unless_the_board_reports_the_expected_config() {
        let mut cfg = serial(OLD);
        let want = cfg.expected_crc();
        let pending = serial(NEW).expected_crc();
        cfg.adoptable = vec![pending];
        assert_eq!(enable_refusal(&cfg, Some(want)), None);
        let why = enable_refusal(&cfg, Some(pending)).unwrap_or_default();
        assert!(
            why.contains(&format!("{pending:#010x}")) && why.contains(&format!("{want:#010x}")),
            "{why}"
        );
        assert!(enable_refusal(&cfg, None).is_some());
        assert_eq!(
            adopt_reported(&mut cfg, Some(pending), patch(NEW)),
            Ok(pending)
        );
        assert_eq!(enable_refusal(&cfg, Some(pending)), None);
    }
}
