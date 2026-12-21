//! G474 link handshake (`host/link/linksup.py _handshake`).

use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use crate::event_tx::EventTx;
use sp2_core::LEGS;
use sp2_core::engine::{ImuFeed, StatusSnapshot};
use sp2_core::wire::*;

use crate::os_rt::elapsed_s;
use crate::protocol::{ConfigPatch, HealthEvent, IpcEvent};
use crate::serial_io::{SerialChannels, SerialConfig, SerialToRt, drain_offline, to_snapshot};
use crate::serial_port::PortFd;
use crate::stop_owed::{self, StopCause, StopEnd, StopOwed, StopSignal};

const CONNECT_TIMEOUT_S: f64 = 3.0;
const REPLY_TIMEOUT_S: f64 = 0.5;
/// s between steady CONFIGs to a G474 that reset (`host/link/linkcore.py` CONFIG_RESEND).
const CONFIG_RESEND_S: f64 = 0.2;
const MPWR_QUERY: u8 = 0xFF;

#[allow(clippy::too_many_arguments)]
pub fn handshake(
    port: &PortFd,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
    dec: &mut Decoder,
    seq: &mut u16,
    probes: &mut ProbeSeqs,
    origin: Instant,
    shutdown: &AtomicBool,
) -> Result<(StatusSnapshot, Option<bool>), String> {
    // The first STATUS before anything is sent: nothing goes to a board whose state is not known (main's linksup.py `_connect`).
    // The probe after it: its reply would otherwise queue behind the STATUS frames the board streams before the host reads (the fake
    // G474's pty backlog, a probe reply 0.5 s late: REPLY_TIMEOUT_S).
    let first = wait_for_status(port, dec, origin, CONNECT_TIMEOUT_S, shutdown, ch, cfg)?;
    let probe = connect_probe(port, dec, probes, origin, shutdown, ch, cfg)?;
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
            // The motor supply is confirmed off before a dark boot is accepted: the connect probe's MPWR_STATE, answered after the open.
            mpwr_on = Some(probe.on);
            dark = !probe.on;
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
            let rep = wait_for_reply(port, dec, *seq, origin, REPLY_TIMEOUT_S, shutdown, ch, cfg)?;
            if !rep.ok {
                return Err(format!("CONFIG refused: {}", rep.text));
            }
            latest = wait_for_status_matching(
                port,
                dec,
                origin,
                CONNECT_TIMEOUT_S,
                shutdown,
                ch,
                cfg,
                |s| s.cfg == want_crc,
            )?;
        }
    }

    let need_stop = matches!(latest.board_state, BoardState::On | BoardState::Enabling)
        || (latest.board_state == BoardState::Booting && latest.drives.contains(&DriveState::On));
    if need_stop {
        let found = latest.board_state;
        let was_booting = found == BoardState::Booting;
        // The stop's outcome goes to the host as it is known (#1303): not written, no reply, or the board's answer.
        let failed = |events: &mut EventTx<IpcEvent>, why: String| {
            let _ = events.push(stop_owed::outcome(
                StopCause::Connect,
                StopEnd::Failed,
                format!("found {found:?} at connect: {why}"),
            ));
            why
        };
        *seq = seq.wrapping_add(1);
        let bytes = encode(&WireMsg::Power(PowerCmd {
            seq: *seq,
            action: PowerAction::Stop,
            leg: None,
        }))
        .map_err(|e| failed(&mut ch.event_tx, e.0))?;
        port.write_resync_frame(&bytes, 100)
            .map_err(|e| failed(&mut ch.event_tx, format!("write startup stop: {e}")))?;
        let rep = wait_for_reply(port, dec, *seq, origin, REPLY_TIMEOUT_S, shutdown, ch, cfg)
            .map_err(|e| {
                failed(
                    &mut ch.event_tx,
                    format!("startup stop written, no reply: {e}"),
                )
            })?;
        let _ = ch.event_tx.push(stop_owed::answered(
            StopCause::Connect,
            rep.ok,
            &format!("found {found:?} at connect; {}", rep.text),
        ));
        if !rep.ok && !was_booting {
            return Err(format!("startup stop refused: {}", rep.text));
        }
        latest = wait_for_status_matching(
            port,
            dec,
            origin,
            CONNECT_TIMEOUT_S,
            shutdown,
            ch,
            cfg,
            |s| s.board_state != BoardState::On,
        )?;
    }
    Ok((latest, mpwr_on))
}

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

/// The connect probe (#1484): the handshake judges the board only by a STATUS it provably sent after the port was opened. What the host
/// held from before the open is read off and never decoded (`PortFd::open`, `drain_held`), but nothing bounds what the layers below the
/// tty (the macOS CDC driver, IOKit, a pending USB transfer) still deliver after it. So the handshake writes an MPWR_QUERY after the open and
/// waits for the MPWR_STATE that answers its seq: the board sent that answer after it read the query, and the link is one FIFO byte stream,
/// so every STATUS decoded after it was sent after the open (`wait_for_status`, the caller). A STATUS or an answer decoded before it is not
/// judged.
///
/// The seq: a stale MPWR_STATE from an earlier connection must not pass for the answer. Each probe's seq is drawn at random (`ProbeSeqs`) and
/// is never one an earlier probe of this process used, so a stale answer to an earlier probe cannot match. Any other stale MPWR_STATE (one
/// answering an earlier process's probe, or an ordinary MPWR command of this process's `seq` counter, `power motor on|off`) matches only if
/// the draw equals its seq, with chance 2^-16, and only if it outlived the drain. The query changes nothing on the board (`fw_mpwr_set`:
/// FW_MPWR_QUERY).
///
/// No answer within REPLY_TIMEOUT_S, the bound on any command's REPLY: the handshake fails, the link stays down, and the serial thread
/// reconnects with its backoff (a board still booting answers a later probe).
fn connect_probe(
    port: &PortFd,
    dec: &mut Decoder,
    probes: &mut ProbeSeqs,
    origin: Instant,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<MpwrState, String> {
    let seq = probes.draw_unused();
    let bytes = encode(&WireMsg::Mpwr(MpwrCmd {
        seq,
        level: MPWR_QUERY,
    }))
    .map_err(|e| e.0)?;
    port.write_all_bounded(&bytes, 100)
        .map_err(|e| format!("write connect probe: {e}"))?;
    wait_for_mpwr(port, dec, seq, origin, REPLY_TIMEOUT_S, shutdown, ch, cfg)
        .map_err(|e| format!("connect probe unanswered: {e}"))
}

/// The seqs of the connect probes (`connect_probe`): random, and never one an earlier probe of this process used.
pub struct ProbeSeqs {
    used: HashSet<u16>,
    draw: Box<dyn FnMut() -> u16 + Send>,
}

impl Default for ProbeSeqs {
    fn default() -> Self {
        Self::drawing(random_u16)
    }
}

impl ProbeSeqs {
    /// Probe seqs from `draw` (tests: a fixed sequence).
    pub fn drawing(draw: impl FnMut() -> u16 + Send + 'static) -> Self {
        Self {
            used: HashSet::new(),
            draw: Box::new(draw),
        }
    }

    /// The next probe's seq: a draw no earlier probe of this process used (once all 2^16 are used they are forgotten and drawing starts over).
    pub fn draw_unused(&mut self) -> u16 {
        if self.used.len() > usize::from(u16::MAX) {
            self.used.clear();
        }
        loop {
            let s = (self.draw)();
            if self.used.insert(s) {
                return s;
            }
        }
    }
}

/// A random u16 from the standard library's OS-seeded hasher keys (no RNG dependency).
fn random_u16() -> u16 {
    use std::hash::{BuildHasher, Hasher};
    let mut h = std::collections::hash_map::RandomState::new().build_hasher();
    h.write_u128(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_nanos()),
    );
    (h.finish() >> 16) as u16
}

fn wait_for_status(
    port: &PortFd,
    dec: &mut Decoder,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<StatusSnapshot, String> {
    wait_for_status_matching(port, dec, origin, timeout_s, shutdown, ch, cfg, |_| true)
}

#[allow(clippy::too_many_arguments)]
fn wait_for_status_matching(
    port: &PortFd,
    dec: &mut Decoder,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
    pred: impl Fn(&StatusSnapshot) -> bool,
) -> Result<StatusSnapshot, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        // The IPC is served while the board is awaited: a client's request gets its answer within a poll slice (#1466).
        drain_offline(ch, cfg, "link offline");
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

#[allow(clippy::too_many_arguments)]
fn wait_for_reply(
    port: &PortFd,
    dec: &mut Decoder,
    want_seq: u16,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<Reply, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        // The IPC is served while the board is awaited: a client's request gets its answer within a poll slice (#1466).
        drain_offline(ch, cfg, "link offline");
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

#[allow(clippy::too_many_arguments)]
fn wait_for_mpwr(
    port: &PortFd,
    dec: &mut Decoder,
    want_seq: u16,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<MpwrState, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        // The IPC is served while the board is awaited: a client's request gets its answer within a poll slice (#1466).
        drain_offline(ch, cfg, "link offline");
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

/// Read G474 console text via `LOG!\n`.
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

pub(crate) struct ConnState {
    pub pending: HashMap<u16, (ReplyTo, f64)>,
    pub pending_origins: HashMap<u16, [i16; LEGS]>,
    /// When the last STATUS was read, on the time its silence is judged on (`LinkTime::status_s`, #1531).
    pub last_rx: f64,
    pub last_cfg_sent: f64,
    /// The config CRC of the board's latest STATUS (the handshake's, then each one read): what `adopt_reported` checks a patch against.
    pub board_cfg: Option<u32>,
    pub driving: bool,
    pub last_fault: Option<String>,
    /// The state of the last STATUS read on this connection: a change is a `board_state` event (#1546).
    pub last_state: Option<BoardState>,
    /// Seqs of the non-Stop power commands written on this connection. A reply that accepts one supersedes an owed stop (#1425).
    pub power_seqs: HashSet<u16>,
    /// The host-silence hold the board reports (HEALTH quiet: its count while quiet now), None when it is not held (SC3, #1199).
    pub held: Option<u32>,
    /// The seq of the MOTION written to end it: its accepted REPLY ends the hold here at once, before the client hears it.
    pub pending_motion: Option<u16>,
    /// The seq of the last Enable written whose processing no STATUS's ack has shown yet (`enables_acked`, #1325).
    pub enable_seq: Option<u16>,
}

/// The owed stop was written on this connection. A host power command written before it is ordered before the stop on the wire, so its
/// reply cannot supersede the stop: only one written after it can (#1425).
pub(crate) fn stop_written(st: &mut ConnState, stop: &mut StopOwed) {
    stop.written();
    st.power_seqs.clear();
}

/// The reply to a host power command other than Stop. An accepted one supersedes the owed stop when it was written after the stop: the host
/// has taken the board back (#1425).
pub(crate) fn power_reply(st: &mut ConnState, stop: &mut StopOwed, seq: u16, ok: bool) {
    if st.power_seqs.remove(&seq) && ok {
        stop.superseded();
    }
}

fn take_state_reply(st: &mut ConnState, seq: u16) -> Option<(ReplyTo, f64)> {
    if matches!(st.pending.get(&seq), Some((ReplyTo::Stop(_), _))) {
        None
    } else {
        st.pending.remove(&seq)
    }
}

pub(crate) fn handle_wire_msg(
    msg: WireMsg,
    cfg: &mut SerialConfig,
    ch: &mut SerialChannels,
    st: &mut ConnState,
    rx_s: f64,
    rx_link_s: f64,
    stop: &mut StopOwed,
) {
    match msg {
        WireMsg::Status(s) => {
            st.board_cfg = Some(s.cfg);
            // The G474 rewrites its fault text a few ms after a fault without changing the state: a new non-empty text is told too.
            let state_changed = st.last_state != Some(s.status.state);
            let fault_text_changed = s.status.fault.is_some() && s.status.fault != st.last_fault;
            if state_changed || fault_text_changed {
                st.last_state = Some(s.status.state);
                let _ = ch.event_tx.push(IpcEvent::BoardState {
                    state: s.status.state.as_str().to_string(),
                    drives: s
                        .status
                        .drives
                        .iter()
                        .map(|d| d.as_str().to_string())
                        .collect(),
                    fault: s.status.fault.clone(),
                });
            }
            if s.status.fault != st.last_fault {
                st.last_fault = s.status.fault.clone();
                let _ = ch.event_tx.push(IpcEvent::BoardFault {
                    fault: s.status.fault.clone(),
                });
            }
            let _ = ch.rt_tx.push(SerialToRt {
                link_up: true,
                status: Some(to_snapshot(&s)),
                held: st.held.is_some(),
            });
        }
        WireMsg::Health(h) => {
            if let Some((begun, quiet_now, _)) = h.quiet {
                st.held = (quiet_now == 1).then_some(begun);
            }
            if let Some(m) = h.mpwr {
                let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            }
            // HEALTH has its own ring (lib.rs): 10 Hz frames must not displace BoardFault or outcomes. A full ring drops its oldest frame and
            // counts it (health_ring.rs), so the newest frame is always kept; each frame carries its receipt (`rx_s`), so a backlog reads old
            // at the host (#1420).
            ch.health_tx.push(HealthEvent::of(&h, rx_s, rx_link_s));
        }
        WireMsg::Reply(r) => {
            power_reply(st, stop, r.seq, r.ok);
            if st.pending_motion == Some(r.seq) {
                st.pending_motion = None;
                if r.ok {
                    // The board ended its hold: RT hears it before the client's reply goes out, so the client's next start is not refused.
                    st.held = None;
                    let _ = ch.rt_tx.push(SerialToRt {
                        link_up: true,
                        status: None,
                        held: false,
                    });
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
            if let Some((to, _)) = st.pending.remove(&r.seq) {
                let _ = ch
                    .event_tx
                    .push(outcome_event(r.seq, to, Some(r.ok), r.text));
            }
        }
        WireMsg::FanState(f) => {
            if let Some((to, _)) = take_state_reply(st, f.seq) {
                let text = format!(
                    "level={} pm={} duty={} kick={}",
                    f.level, f.pm, f.duty, f.kick
                );
                let _ = ch.event_tx.push(outcome_event(f.seq, to, Some(true), text));
            }
        }
        WireMsg::LightState(l) => {
            if let Some((to, _)) = take_state_reply(st, l.seq) {
                let text = format!("level={}", l.level);
                let _ = ch.event_tx.push(outcome_event(l.seq, to, Some(true), text));
            }
        }
        WireMsg::MpwrState(m) => {
            let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            if let Some((to, _)) = take_state_reply(st, m.seq) {
                let text = format!("on={} ms={} dwell_ms={}", m.on, m.ms, m.dwell_ms);
                let _ = ch.event_tx.push(outcome_event(m.seq, to, Some(true), text));
            }
        }
        WireMsg::AuxLine(a) => {
            let imu = sp2_core::imu::parse(&a.text)
                .and_then(|line| ImuFeed::of(line, rx_link_s.is_finite().then_some(rx_link_s)));
            if let Some(feed) = imu {
                let _ = ch.imu_tx.push(feed);
            }
            let _ = ch.event_tx.push(IpcEvent::AuxLine {
                seq: a.seq,
                text: a.text,
                rx_link_s: rx_link_s.is_finite().then_some(rx_link_s),
            });
        }
        _ => {}
    }
}

pub(crate) fn expire_pending(
    pending: &mut HashMap<u16, (ReplyTo, f64)>,
    now: f64,
    event_tx: &mut EventTx<IpcEvent>,
) {
    pending.retain(|seq, (to, deadline)| {
        if now >= *deadline {
            let _ = event_tx.push(outcome_event(*seq, *to, None, "reply timeout".to_string()));
            false
        } else {
            true
        }
    });
}

pub(crate) fn fail_pending(
    pending: &mut HashMap<u16, (ReplyTo, f64)>,
    event_tx: &mut EventTx<IpcEvent>,
    why: &str,
) {
    for (seq, (to, _)) in pending.drain() {
        let _ = event_tx.push(outcome_event(seq, to, None, format!("link lost: {why}")));
    }
}

/// Who is told the outcome of a pending frame: a client by its IPC id, or nobody for a steady CONFIG, whose outcome is a
/// `config_reply` event, not a `reply` (#1278), or for a stop the daemon wrote, whose outcome is a `stop_outcome` event (#1303).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReplyTo {
    Client(u64),
    Steady,
    Stop(StopSignal),
}

/// The event that tells a pending frame's outcome. `answer` is the board's (Some(ok)), or None where no reply came: the reply timed
/// out or the link went down, and `text` says which.
fn outcome_event(seq: u16, to: ReplyTo, answer: Option<bool>, text: String) -> IpcEvent {
    match (to, answer) {
        (ReplyTo::Stop(signal), Some(ok)) => stop_owed::signal_answered(signal, ok, &text),
        (ReplyTo::Stop(signal), None) => stop_owed::signal_outcome(
            signal,
            StopEnd::Failed,
            format!("written, no reply: {text}"),
        ),
        (ReplyTo::Client(id), answer) => IpcEvent::Reply {
            id,
            ok: answer.unwrap_or(false),
            text,
        },
        (ReplyTo::Steady, answer) => IpcEvent::ConfigReply {
            seq,
            ok: answer.unwrap_or(false),
            text,
        },
    }
}

#[cfg(test)]
mod tests {
    #![allow(clippy::expect_used)]
    use super::*;

    #[test]
    fn aux_events_keep_the_serial_link_receipt_or_explicit_unknown() {
        let (mut ch, _, mut events) = crate::serial_io::offline_tests::channels();
        let mut cfg = serial([0; LEGS]);
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: None,
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        for (link_time, expected) in [(4.25, Some(4.25)), (f64::NAN, None)] {
            handle_wire_msg(
                WireMsg::AuxLine(AuxLine {
                    seq: 8,
                    text: "pong 123".to_string(),
                }),
                &mut cfg,
                &mut ch,
                &mut st,
                8.5,
                link_time,
                &mut StopOwed::default(),
            );
            let event = events.pop().expect("AUX event");
            assert!(
                matches!(event, IpcEvent::AuxLine { seq: 8, rx_link_s, .. } if rx_link_s == expected)
            );
        }
    }

    #[test]
    fn stop_reply_keeps_the_token_of_its_own_wire_sequence() {
        let a = StopSignal {
            cause: StopCause::Operator,
            token: 41,
        };
        let b = StopSignal {
            cause: StopCause::Operator,
            token: 42,
        };
        let first = outcome_event(8, ReplyTo::Stop(a), Some(false), "refused".to_string());
        let second = outcome_event(9, ReplyTo::Stop(b), Some(true), "ok".to_string());
        assert!(matches!(
            first,
            IpcEvent::StopOutcome {
                token: Some(41),
                ok: false,
                refused: true,
                ..
            }
        ));
        assert!(matches!(
            second,
            IpcEvent::StopOutcome {
                token: Some(42),
                ok: true,
                refused: false,
                ..
            }
        ));
    }

    #[test]
    fn unrelated_state_with_stop_sequence_cannot_confirm_stop() {
        let (mut ch, _ipc, mut events) = crate::serial_io::offline_tests::channels();
        let mut cfg = serial([0; LEGS]);
        let signal = StopSignal {
            cause: StopCause::Operator,
            token: 42,
        };
        let mut st = ConnState {
            pending: HashMap::from([(7, (ReplyTo::Stop(signal), 1.0))]),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: None,
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        let mut stop = StopOwed::default();
        let messages = [
            WireMsg::FanState(FanState {
                seq: 7,
                level: 1,
                pm: 2,
                duty: 3,
                kick: false,
            }),
            WireMsg::LightState(LightState { seq: 7, level: 4 }),
            WireMsg::MpwrState(MpwrState {
                seq: 7,
                on: true,
                ms: 5,
                dwell_ms: 6,
            }),
        ];
        let mut saw_motor_supply = false;
        for msg in messages {
            handle_wire_msg(msg, &mut cfg, &mut ch, &mut st, 0.0, 0.0, &mut stop);
            assert_eq!(st.pending.get(&7), Some(&(ReplyTo::Stop(signal), 1.0)));
            while let Ok(event) = events.pop() {
                if matches!(event, IpcEvent::MotorSupply { on: true }) {
                    saw_motor_supply = true;
                }
                assert!(!matches!(event, IpcEvent::StopOutcome { .. }));
            }
        }
        assert!(saw_motor_supply);
        handle_wire_msg(
            WireMsg::Reply(Reply {
                seq: 7,
                ok: true,
                text: "actual stop".to_string(),
            }),
            &mut cfg,
            &mut ch,
            &mut st,
            0.0,
            0.0,
            &mut stop,
        );
        assert!(!st.pending.contains_key(&7));
        assert!(matches!(
            events.pop(),
            Ok(IpcEvent::StopOutcome {
                token: Some(42),
                ok: true,
                ..
            })
        ));
    }

    fn drain(rx: &mut rtrb::Consumer<IpcEvent>) -> Vec<IpcEvent> {
        std::iter::from_fn(|| rx.pop().ok()).collect()
    }

    #[test]
    fn a_power_reply_supersedes_the_owed_stop_only_when_its_command_came_after_the_stop() {
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: None,
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        let mut stop = StopOwed::default();
        st.power_seqs.insert(5); // an Enable written before the operator's Stop
        stop.raise(StopCause::Operator);
        stop_written(&mut st, &mut stop);
        power_reply(&mut st, &mut stop, 5, true); // its ok reply lands after the stop was written
        assert!(
            stop.is_owed(),
            "an Enable written before the stop must not clear it"
        );
        st.power_seqs.insert(6); // an Enable the host sends after the stop
        power_reply(&mut st, &mut stop, 6, false);
        assert!(stop.is_owed(), "a refused Enable does not clear it");
        st.power_seqs.insert(7);
        power_reply(&mut st, &mut stop, 7, true);
        assert!(
            !stop.is_owed(),
            "an accepted Enable written after the stop supersedes it"
        );
    }

    #[test]
    fn steady_config_timeout_is_a_config_reply_and_a_client_timeout_stays_a_reply() {
        let (tx, mut rx) = rtrb::RingBuffer::<IpcEvent>::new(8);
        let mut tx = EventTx::new(tx, Default::default());
        let mut pending = HashMap::new();
        pending.insert(4u16, (ReplyTo::Steady, 1.0));
        pending.insert(5u16, (ReplyTo::Client(9), 1.0));
        expire_pending(&mut pending, 2.0, &mut tx);
        assert!(pending.is_empty());
        let got = drain(&mut rx);
        assert_eq!(got.len(), 2);
        assert!(got.iter().any(|e| matches!(
            e,
            IpcEvent::ConfigReply { seq: 4, ok: false, text } if text.as_str() == "reply timeout"
        )));
        assert!(got.iter().any(|e| matches!(
            e,
            IpcEvent::Reply { id: 9, ok: false, text } if text.as_str() == "reply timeout"
        )));
    }

    /// #1303: a stop the daemon wrote is pending on its seq. Its reply tells the board's answer; no reply by the timeout, or a link
    /// lost before it, is a failed stop, never a taken one.
    #[test]
    fn a_written_stop_ends_as_taken_refused_or_failed_by_its_reply() {
        let (tx, mut rx) = rtrb::RingBuffer::<IpcEvent>::new(8);
        let mut tx = EventTx::new(tx, Default::default());
        let mut pending = HashMap::new();
        pending.insert(1u16, (ReplyTo::Stop(StopCause::Operator.into()), 1.0));
        pending.insert(2u16, (ReplyTo::Stop(StopCause::Trip.into()), 9.0));
        expire_pending(&mut pending, 2.0, &mut tx);
        fail_pending(&mut pending, &mut tx, "port closed");
        let ends = |evs: Vec<IpcEvent>| -> Vec<(String, bool, bool, String)> {
            evs.into_iter()
                .filter_map(|e| match e {
                    IpcEvent::StopOutcome {
                        cause,
                        ok,
                        refused,
                        text,
                        ..
                    } => Some((cause, ok, refused, text)),
                    _ => None,
                })
                .collect()
        };
        assert_eq!(
            ends(drain(&mut rx)),
            vec![
                (
                    "operator".to_string(),
                    false,
                    false,
                    "written, no reply: reply timeout".to_string()
                ),
                (
                    "trip".to_string(),
                    false,
                    false,
                    "written, no reply: link lost: port closed".to_string()
                ),
            ]
        );
        let replied = [
            outcome_event(
                3,
                ReplyTo::Stop(StopCause::LinkLoss.into()),
                Some(true),
                String::new(),
            ),
            outcome_event(
                4,
                ReplyTo::Stop(StopCause::Operator.into()),
                Some(false),
                "stop: not while off".to_string(),
            ),
        ];
        assert_eq!(
            ends(replied.into()),
            vec![
                (
                    "link_loss".to_string(),
                    true,
                    false,
                    "the board accepted it".to_string()
                ),
                (
                    "operator".to_string(),
                    false,
                    true,
                    "the board refused it: stop: not while off".to_string()
                ),
            ]
        );
    }

    #[test]
    fn a_link_loss_fails_a_steady_config_as_a_config_reply() {
        let (tx, mut rx) = rtrb::RingBuffer::<IpcEvent>::new(4);
        let mut tx = EventTx::new(tx, Default::default());
        let mut pending = HashMap::new();
        pending.insert(7u16, (ReplyTo::Steady, 9.0));
        fail_pending(&mut pending, &mut tx, "port closed");
        assert!(pending.is_empty());
        let got = drain(&mut rx);
        assert!(matches!(
            got.as_slice(),
            [IpcEvent::ConfigReply { seq: 7, ok: false, text }] if text.as_str() == "link lost: port closed"
        ));
    }

    fn serial(turns: [i16; LEGS]) -> SerialConfig {
        SerialConfig {
            device: String::new(),
            expected_fw: None,
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1, -1, 1, -1, 1, -1],
            turns,
            current: [3000; LEGS],
            q_ref: None,
            adoptable: Vec::new(),
            link_timeout_s: 0.3,
        }
    }

    fn patch(turns: [i16; LEGS]) -> ConfigPatch {
        ConfigPatch {
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1, -1, 1, -1, 1, -1],
            turns,
            current: [3000; LEGS],
            q_ref: Some([Some(0.5), None, None, None, None, Some(-0.25)]),
        }
    }

    fn board(state: BoardState, drive: DriveState, cfg: u32) -> StatusMsg {
        StatusMsg {
            seq: 1,
            status: Status {
                t: [0.0; LEGS],
                q: [0.0; LEGS],
                state,
                drives: [drive; LEGS],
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

    const OLD: [i16; LEGS] = [0, 1, -2, 3, 0, 5];
    const NEW: [i16; LEGS] = [0, 1, -2, 3, 0, 6];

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

    /// #1484: the handshake judges the board only by a STATUS decoded after the answer to its own connect probe. The board is On. Before the
    /// open the port holds Off STATUS frames and an MPWR_STATE with the probe's very seq (an earlier connection's answer): the drain must read
    /// them off, undecoded. After the open, frames the drain cannot reach still come first (layers below the tty): an MPWR_STATE with another
    /// seq and three Off STATUS frames with new seqs, each in its own read. Then the board answers the probe and streams On. The startup stop
    /// must be written.
    #[test]
    fn the_handshake_judges_the_board_only_after_the_answer_to_its_own_probe() {
        use std::sync::Arc;
        use std::sync::atomic::AtomicUsize;
        use std::time::Duration;
        const PROBE: u16 = 0x5a5a;
        const EARLIER_PROBE: u16 = 0x1234;
        let mut cfg = serial([0; LEGS]);
        let crc = cfg.expected_crc();
        let pty = crate::serial_port::TestPty::open();
        let (master, slave, path) = (pty.master, pty.slave, pty.path.clone());
        let put = move |msg: &WireMsg| {
            let b = encode(msg).expect("encode");
            // SAFETY: write to the open master fd from a valid buffer.
            let n = unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
            assert_eq!(n, b.len() as isize, "write to the pty");
        };
        let status = move |seq: u16, state: BoardState| {
            let mut s = board(state, DriveState::On, crc);
            s.seq = seq;
            if state == BoardState::Off {
                s.status.drives = [DriveState::Off; LEGS];
            }
            WireMsg::Status(s)
        };
        let answer = |seq: u16| {
            WireMsg::MpwrState(MpwrState {
                seq,
                on: true,
                ms: 0,
                dwell_ms: 0,
            })
        };
        // Before the open: what nobody read while the board was off, and the probe seq's answer from an earlier connection.
        let past = [
            status(1, BoardState::Off),
            answer(PROBE),
            status(2, BoardState::Off),
        ];
        past.iter().for_each(&put);
        let want: usize = past.iter().map(|m| encode(m).expect("encode").len()).sum();
        // The port holds them at the open: a Linux pty may still be handing them to the line discipline (`held_after`).
        assert_eq!(
            crate::serial_port::held_after(slave, want),
            want,
            "the pty holds what was written"
        );
        let port = PortFd::open(&path, None).expect("open the pty");
        let stops = Arc::new(AtomicUsize::new(0));
        let done = Arc::new(AtomicBool::new(false));
        let fake = {
            let (stops, done) = (Arc::clone(&stops), Arc::clone(&done));
            std::thread::spawn(move || {
                let mut dec = Decoder::new();
                let mut buf = [0u8; 512];
                let (mut seq, mut state, mut heard) = (10u16, BoardState::On, false);
                while !done.load(Ordering::Relaxed) {
                    // SAFETY: read from the open master fd into a valid buffer (O_NONBLOCK is not set: poll first).
                    let mut pfd = libc::pollfd {
                        fd: master,
                        events: libc::POLLIN,
                        revents: 0,
                    };
                    let n = if unsafe { libc::poll(&mut pfd, 1, 2) } > 0 {
                        unsafe { libc::read(master, buf.as_mut_ptr().cast(), buf.len()) }
                    } else {
                        0
                    };
                    for msg in dec.feed(&buf[..n.max(0) as usize]) {
                        match msg {
                            WireMsg::Mpwr(q) => {
                                if !heard {
                                    // What the drain could not reach comes first, each frame in its own read.
                                    heard = true;
                                    for m in [
                                        answer(EARLIER_PROBE),
                                        status(3, BoardState::Off),
                                        status(4, BoardState::Off),
                                        status(5, BoardState::Off),
                                    ] {
                                        put(&m);
                                        std::thread::sleep(Duration::from_millis(30));
                                    }
                                }
                                put(&answer(q.seq));
                            }
                            WireMsg::Power(p) if p.action == PowerAction::Stop => {
                                stops.fetch_add(1, Ordering::Relaxed);
                                state = BoardState::Stopped;
                                put(&WireMsg::Reply(Reply {
                                    seq: p.seq,
                                    ok: true,
                                    text: String::new(),
                                }));
                            }
                            _ => {}
                        }
                    }
                    // A G474 streams STATUS whether or not it is asked (the host waits for the first one before it sends anything).
                    seq = seq.wrapping_add(1);
                    put(&status(seq, state));
                }
            })
        };
        let (mut ch, _ipc, _events) = crate::serial_io::offline_tests::channels();
        let mut probes = ProbeSeqs::drawing(|| PROBE);
        let got = handshake(
            &port,
            &mut ch,
            &mut cfg,
            &mut Decoder::new(),
            &mut 0,
            &mut probes,
            Instant::now(),
            &AtomicBool::new(false),
        );
        done.store(true, Ordering::Relaxed);
        fake.join().expect("the fake board");
        drop(port);
        pty.close();
        let (snap, _) = got.expect("the handshake");
        assert_eq!(
            stops.load(Ordering::Relaxed),
            1,
            "the board is On: the startup stop must be written once"
        );
        assert_eq!(snap.board_state, BoardState::Stopped);
    }

    /// #1565: a board whose first STATUS carries another firmware than the expected one is refused at connect, before any CONFIG is written.
    /// The incident's pair: the board reported 0x9902286B, the calibration's meta.fw was 0xA4D43B18.
    #[test]
    fn a_connect_to_another_firmware_is_refused_before_any_config() {
        use std::sync::Arc;
        const PROBE: u16 = 0x5a5a;
        let mut cfg = serial([0; LEGS]);
        cfg.expected_fw = Some(0xA4D4_3B18);
        let pty = crate::serial_port::TestPty::open();
        let (master, path) = (pty.master, pty.path.clone());
        let mut first = board(BoardState::Off, DriveState::Off, 0x98F1_7F56);
        first.fw = 0x9902_286B;
        // The fake board streams the STATUS from the start and answers each connect probe (the query's own seq), as the G474 does.
        let done = Arc::new(AtomicBool::new(false));
        let fake = {
            let done = Arc::clone(&done);
            std::thread::spawn(move || {
                let mut dec = Decoder::new();
                let mut buf = [0u8; 512];
                while !done.load(Ordering::Relaxed) {
                    // SAFETY: read from the open master fd into a valid buffer (poll first: O_NONBLOCK is not set).
                    let mut pfd = libc::pollfd {
                        fd: master,
                        events: libc::POLLIN,
                        revents: 0,
                    };
                    let n = if unsafe { libc::poll(&mut pfd, 1, 2) } > 0 {
                        unsafe { libc::read(master, buf.as_mut_ptr().cast(), buf.len()) }
                    } else {
                        0
                    };
                    for msg in dec.feed(&buf[..n.max(0) as usize]) {
                        if let WireMsg::Mpwr(q) = msg {
                            let b = encode(&WireMsg::MpwrState(MpwrState {
                                seq: q.seq,
                                on: false,
                                ms: 0,
                                dwell_ms: 0,
                            }))
                            .expect("encode");
                            // SAFETY: write to the open master fd from a valid buffer.
                            unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
                        }
                    }
                    // The board streams STATUS from the start, as the G474 does: the handshake waits for the first STATUS before its probe.
                    {
                        let b = encode(&WireMsg::Status(first.clone())).expect("encode");
                        // SAFETY: write to the open master fd from a valid buffer.
                        unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
                    }
                }
            })
        };
        let port = PortFd::open(&path, None).expect("open the pty");
        let (mut ch, _ipc, _events) = crate::serial_io::offline_tests::channels();
        let got = handshake(
            &port,
            &mut ch,
            &mut cfg,
            &mut Decoder::new(),
            &mut 0,
            &mut ProbeSeqs::drawing(|| PROBE),
            Instant::now(),
            &AtomicBool::new(false),
        );
        done.store(true, Ordering::Relaxed);
        fake.join().expect("the fake board");
        drop(port);
        pty.close();
        let why = got.expect_err("the handshake must refuse another firmware");
        assert_eq!(why, "firmware 0x9902286b != expected 0xa4d43b18");
    }

    /// The host sends nothing to a board before its first STATUS (main's linksup.py `_connect`: "nothing is sent to a machine whose state
    /// is not known"). This board streams from the start, as a G474 does, and answers only what it is asked; the host's bytes are
    /// counted on the master at 30 ms, before the board's first STATUS is a moment old.
    #[test]
    fn the_handshake_sends_nothing_before_the_first_status() {
        use std::sync::Arc;
        use std::sync::atomic::AtomicBool as Flag;
        use std::time::Duration;
        let mut cfg = serial([0; LEGS]);
        let crc = cfg.expected_crc();
        let pty = crate::serial_port::TestPty::open();
        let (master, path) = (pty.master, pty.path.clone());
        let port = PortFd::open(&path, None).expect("open the pty");
        let done = Arc::new(Flag::new(false));
        let early = Arc::new(Flag::new(false));
        let fake = {
            let (done, early) = (Arc::clone(&done), Arc::clone(&early));
            std::thread::spawn(move || {
                let write = |msg: &WireMsg| {
                    let b = encode(msg).expect("encode");
                    // SAFETY: write to the open master fd from a valid buffer.
                    let n = unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
                    assert_eq!(n, b.len() as isize, "write to the pty");
                };
                std::thread::sleep(Duration::from_millis(30));
                let mut pending: libc::c_int = 0;
                // SAFETY: FIONREAD on the master counts the bytes the host wrote that nobody has read yet.
                unsafe { libc::ioctl(master, libc::FIONREAD, &mut pending) };
                early.store(pending > 0, Ordering::Relaxed);
                let mut dec = Decoder::new();
                let mut buf = [0u8; 512];
                let mut seq = 1u16;
                while !done.load(Ordering::Relaxed) {
                    let mut s = board(BoardState::Off, DriveState::On, crc);
                    s.seq = seq;
                    s.status.drives = [DriveState::Off; LEGS];
                    write(&WireMsg::Status(s));
                    seq = seq.wrapping_add(1);
                    let mut pfd = libc::pollfd {
                        fd: master,
                        events: libc::POLLIN,
                        revents: 0,
                    };
                    // SAFETY: poll the master fd for input, then read it into a valid buffer.
                    if unsafe { libc::poll(&mut pfd, 1, 10) } > 0 {
                        let n = unsafe { libc::read(master, buf.as_mut_ptr().cast(), buf.len()) };
                        for msg in dec.feed(&buf[..n.max(0) as usize]) {
                            if let WireMsg::Mpwr(m) = msg {
                                write(&WireMsg::MpwrState(MpwrState {
                                    seq: m.seq,
                                    on: false,
                                    ms: 0,
                                    dwell_ms: 0,
                                }));
                            }
                        }
                    }
                }
            })
        };
        let (mut ch, _ipc, _events) = crate::serial_io::offline_tests::channels();
        let mut probes = ProbeSeqs::drawing(|| 0x5a5a);
        let got = handshake(
            &port,
            &mut ch,
            &mut cfg,
            &mut Decoder::new(),
            &mut 0,
            &mut probes,
            Instant::now(),
            &AtomicBool::new(false),
        );
        done.store(true, Ordering::Relaxed);
        fake.join().expect("the board");
        drop(port);
        pty.close();
        assert!(
            got.is_ok(),
            "the handshake with a streaming board: {:?}",
            got.as_ref().err()
        );
        assert!(
            !early.load(Ordering::Relaxed),
            "the host wrote before the board's first STATUS"
        );
    }

    /// The probe seqs never repeat within a process, whatever the draw gives (#1484: a stale answer to an earlier probe cannot match).
    #[test]
    fn a_probe_seq_is_never_one_this_process_used() {
        let mut draws = [7u16, 7, 7, 9, 7, 9, 11].into_iter();
        let mut probes = ProbeSeqs::drawing(move || draws.next().expect("a draw"));
        assert_eq!(
            [
                probes.draw_unused(),
                probes.draw_unused(),
                probes.draw_unused()
            ],
            [7, 9, 11]
        );
    }

    /// LOG! text cut out of a stream of COBS frames. testdata/serial_diag holds the AppC emulator's output (host/emu/applib.py): frames
    /// interleaved with the console text, and the expected text.
    fn diag_bytes(name: &str) -> Vec<u8> {
        let path = format!("{}/testdata/serial_diag/{name}", env!("CARGO_MANIFEST_DIR"));
        std::fs::read(path).expect("a serial_diag fixture")
    }

    fn diag_text(name: &str) -> String {
        String::from_utf8(diag_bytes(name)).expect("ASCII text")
    }

    #[test]
    fn diag_text_comes_out_of_a_stream_of_frames_exactly() {
        let raw = diag_bytes("mixed.bin");
        assert!(raw.contains(&0), "the frames are in the stream");
        assert_eq!(extract_diag_text(&raw), diag_text("mixed.txt"));
    }

    #[test]
    fn diag_a_stream_of_frames_alone_has_no_text() {
        assert_eq!(extract_diag_text(&diag_bytes("frames.bin")), "");
    }

    #[test]
    fn diag_text_alone_is_text() {
        assert_eq!(
            extract_diag_text(&diag_bytes("text.bin")),
            diag_text("text.bin")
        );
    }

    #[test]
    fn diag_text_without_the_terminator_is_all_text() {
        let raw = b"N x|reset=0\nM \nP tick n=0";
        assert_eq!(extract_diag_text(raw), "N x|reset=0\nM \nP tick n=0");
    }

    #[test]
    fn diag_a_frame_between_two_pieces_of_the_text_is_taken_out_and_the_text_joins() {
        let text = diag_bytes("text_reset3.txt");
        let frames = diag_bytes("frames_after.bin");
        let mut raw = text[..128].to_vec();
        raw.extend_from_slice(&frames);
        raw.extend_from_slice(&text[128..]);
        assert_eq!(extract_diag_text(&raw), diag_text("text_reset3.txt"));
    }

    #[test]
    fn diag_bytes_after_the_terminator_are_not_text() {
        let frames = diag_bytes("frames_after.bin");
        assert!(frames.contains(&0), "the frames are in the stream");
        let mut raw = diag_bytes("text_reset3.txt");
        raw.extend_from_slice(&frames[..frames.len() - 7]);
        let got = extract_diag_text(&raw);
        assert_eq!(got, diag_text("text_reset3.txt"));
        assert!(got.ends_with("LOG end\n"));
    }
}
