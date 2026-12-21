//! Thread 2 (`serial-io`): non-blocking POSIX serial/pty transport, G474
//! handshake, COBS+CRC framing, and link supervision.
//!
//! Runs completely decoupled from `rt-tick` via `rtrb` ring buffers so even a
//! 170 ms USB bulk-out stall never blocks the 800 Hz state machine.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::Consumer;

use crate::event_tx::EventTx;
use sp2_core::LEGS;
use sp2_core::clock::ClockModel;
use sp2_core::engine::{Abandon, StatusSnapshot};
use sp2_core::wire::*;

use crate::diag::warn;
use crate::health_ring::DropOldestRing;
use crate::imu_range::{ImuRange, write_ask};
use crate::link_clock::LinkTime;
use crate::link_stats::{LinkStats, acked, missed_between};
use crate::os_rt::{elapsed_s, promote_serial_io};
use crate::protocol::{ConfigPatch, HealthEvent, IpcEvent};
use crate::rawlog::{
    HealthWatch, QUIET_LIMIT_S, QuietEvent, QuietWatch, RawHealth, RawStats, RawTap,
};
use crate::reader_history::{Beat, Phase, TargetBeat};
use crate::serial_handshake::{
    ConnState, ProbeSeqs, ReplyTo, adopt_reported, enable_refusal, expire_pending, fail_pending,
    handle_wire_msg, handshake, maybe_resend_config, read_diag_log, stop_written,
};
use crate::serial_port::PortFd;
use crate::stop_owed::{self, StopCause, StopEnd, StopOwed, StopSignal};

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
    Target {
        tag_s: f64,
        q: [f64; LEGS],
    },
    /// A stop the rt tick decided, with its cause (#1303).
    PowerStop(StopSignal),
}

/// Outbound RPC commands from `ipc-bridge` into `serial-io`.
#[derive(Debug, Clone)]
pub enum IpcToSerial {
    /// The host's explicit request for a new motion (SC3, #1199): a MOTION naming the hold the board reports, written only while it holds.
    ResumeMotion {
        ipc_id: u64,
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
    /// The board's config taken as the daemon's expected one, no frame written (serial_handshake.rs `adopt_reported`, #1331).
    Adopt {
        ipc_id: u64,
        cfg: ConfigPatch,
    },
    /// The daemon's `adoptable` set replaced (#1348).
    Adoptable {
        ipc_id: u64,
        crcs: Vec<u32>,
    },
    /// The reference every CONFIG carries replaced (#1513): the host's, never the board's reads.
    QRef {
        ipc_id: u64,
        q_ref: [Option<f32>; LEGS],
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
    /// The board holds after a host silence (HEALTH quiet, SC3 #1199): its motion is over until a MOTION ends the hold (`resume_motion`).
    pub held: bool,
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
    pub rt_tx: EventTx<SerialToRt>,
    /// The plate IMU's lines for the moving-gyro alarm (`sp2_core::engine::gyro`). A full ring loses samples; the alarm sees that as a gap.
    pub imu_tx: EventTx<sp2_core::engine::ImuFeed>,
    pub event_tx: EventTx<IpcEvent>,
    /// HEALTH frames at 10 Hz: a ring of their own, so they cannot displace the events on `event_tx`. Full, it drops its oldest frame.
    pub health_tx: Arc<DropOldestRing<HealthEvent>>,
    pub beat: Beat,
    /// The TARGETs written with the board on (the link watch's `target` silence, #945).
    pub target: TargetBeat,
    /// The raw link log this thread writes every byte of the link to; None: no raw log.
    pub raw: Option<RawWire>,
    /// The link's counters, read by the RT thread into each telemetry frame (#1325).
    pub stats: Arc<LinkStats>,
}

/// The raw log as the serial thread takes it over: the tap its ports record through, and the log's counters.
pub struct RawWire {
    pub tap: RawTap,
    pub stats: Arc<RawStats>,
}

/// The watches over the raw log, fed by the serial thread: a log that stops growing while the link is up is reported once,
/// and its end once (`QuietWatch`, #1319); the records it drops and a write that stopped it are reported (`HealthWatch`,
/// #1445). The reports are IPC events.
struct Silence {
    watch: QuietWatch,
    health: HealthWatch,
    stats: Arc<RawStats>,
}

impl Silence {
    fn observe(&mut self, link_up: bool, now: f64, events: &mut EventTx<IpcEvent>) {
        let bytes = self.stats.appended_bytes.load(Ordering::Relaxed);
        let quiet = match self.watch.observe(link_up, bytes, now) {
            Some(QuietEvent::Silent { for_s }) => Some(IpcEvent::RawSilent { for_s }),
            Some(QuietEvent::Cleared) => Some(IpcEvent::RawResumed),
            None => None,
        };
        if let Some(ev) = quiet {
            let _ = events.push(ev);
        }
        self.observe_health(now, events);
    }

    /// Reports the log's drops and failure. An event the ring has no room for is offered again on the next look: a wait, so it is offered
    /// without a count (`EventTx::offer`), unlike the quiet report, which is not offered again.
    fn observe_health(&mut self, now: f64, events: &mut EventTx<IpcEvent>) {
        let Some(ev) = self.health.observe(&self.stats, now) else {
            return;
        };
        let wire = match &ev {
            RawHealth::Dropped { dropped } => IpcEvent::RawDropped { dropped: *dropped },
            RawHealth::Failed {
                errors,
                dropped,
                reason,
            } => IpcEvent::RawFailed {
                errors: *errors,
                dropped: *dropped,
                reason: reason.clone(),
            },
        };
        if events.offer(wire).is_ok() {
            self.health.sent(&ev, now);
        }
    }
}

/// The reason of the link-up report: the board's firmware as accepted and the expected one (`none`: the daemon was given no expected fw).
pub fn connected_reason(board_fw: u32, expected_fw: Option<u32>) -> String {
    match expected_fw {
        Some(want) => format!("connected: board fw {board_fw:#010x}, expected {want:#010x}"),
        None => format!("connected: board fw {board_fw:#010x}, expected none"),
    }
}

pub fn run_serial_thread(
    mut cfg: SerialConfig,
    origin: Instant,
    shutdown: Arc<AtomicBool>,
    power_stop_pending: Arc<AtomicU64>,
    mut ch: SerialChannels,
    mut link: LinkTime,
) {
    // This thread drains STATUS: unpromoted, a loaded machine starves it past
    // MOTION_READ_MAX_AGE_S and the link is declared lost (#1699).
    match promote_serial_io() {
        Ok(class) => warn(&format!("sp2-daemon serial-io: scheduling class {class}")),
        Err(msg) => warn(&format!(
            "sp2-daemon serial-io: {msg} (continuing without the full real-time class)"
        )),
    }
    let mut seq: u16 = 0;
    let mut probes = ProbeSeqs::default();
    let mut backoff_ms = RECONNECT_MIN_MS;
    let mut connected_before = false;
    // Preserve the uplink baseline when reopening the pipe. A late burst is not
    // a new offset, however large; only a backwards board clock starts it over.
    let mut status_clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
    // The stop still owed to the board. It outlives the link: see `StopOwed` (#1425).
    let mut stop = StopOwed::default();
    // One tap for the whole thread: every reconnect's port records through it, so the raw log goes on across reconnects.
    let (tap, mut silence) = match ch.raw.take() {
        Some(RawWire { tap, stats }) => (
            Some(Rc::new(RefCell::new(tap))),
            Some(Silence {
                watch: QuietWatch::new(QUIET_LIMIT_S),
                health: HealthWatch::default(),
                stats,
            }),
        ),
        None => (None, None),
    };
    while !shutdown.load(Ordering::Relaxed) {
        if let Some(s) = silence.as_mut() {
            s.observe(false, elapsed_s(origin), &mut ch.event_tx);
        }
        // The power-stop latch is not cleared here: it becomes the owed stop when the link comes up (#1425).
        drain_offline(&mut ch, &mut cfg, "link offline");
        let _ = ch.rt_tx.push(SerialToRt {
            link_up: false,
            status: None,
            held: false,
        });
        let port = match PortFd::open(&cfg.device, tap.clone()) {
            Ok(p) => p,
            Err(e) => {
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: false,
                    reason: format!("open {}: {e}", cfg.device),
                    lost: false,
                });
                sleep_interruptible(&shutdown, backoff_ms);
                backoff_ms = (backoff_ms * 2).min(RECONNECT_MAX_MS);
                continue;
            }
        };
        let mut dec = Decoder::new();
        let shaken = handshake(
            &port,
            &mut ch,
            &mut cfg,
            &mut dec,
            &mut seq,
            &mut probes,
            origin,
            &shutdown,
        );
        // What the handshake decoded is counted whatever its end (#1325); the connected loop counts on from here.
        ch.stats.statuses(dec.statuses);
        ch.stats.bad(dec.bad);
        match shaken {
            Ok((first_snap, initial_mpwr)) => {
                backoff_ms = RECONNECT_MIN_MS;
                if connected_before {
                    ch.stats.reconnected();
                }
                connected_before = true;
                drain_offline(&mut ch, &mut cfg, "stale command queued before reconnect");
                // A stop requested while the link was down is owed on this connection. It is converted before `connected`
                // decides whether the board has taken it; left latched, the first flush would raise it again after that (#1425).
                if let Some(signal) =
                    StopSignal::from_word(power_stop_pending.swap(0, Ordering::AcqRel))
                {
                    stop.raise_signal(signal);
                }
                stop.connected(first_snap.board_state, &first_snap.drives);
                // The connect report names the firmware the board accepted and the one this daemon expected (#1565), so a pin
                // incident is provable from the host's log.
                let reason = connected_reason(first_snap.fw, cfg.expected_fw);
                let _ = ch.rt_tx.push(SerialToRt {
                    link_up: true,
                    status: Some(first_snap),
                    held: false,
                });
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: true,
                    reason,
                    lost: false,
                });
                if let Some(on) = initial_mpwr {
                    let _ = ch.event_tx.push(IpcEvent::MotorSupply { on });
                }
                let mut held: HeldEnable = None;
                let ended = pump_connected(
                    &port,
                    &mut cfg,
                    &mut dec,
                    &mut seq,
                    origin,
                    &shutdown,
                    &power_stop_pending,
                    &mut ch,
                    &mut status_clock,
                    &mut link,
                    &mut silence,
                    first_snap.now_s,
                    &mut stop,
                    first_snap.cfg,
                    &mut held,
                );
                if let Some((rpc, _)) = held.take() {
                    refuse_rpc(&mut ch, &rpc, UNANCHORED_ENABLE);
                }
                let (why, lost) = ended.count(&ch.stats);
                // The loop is out: its history ends here, before the stop below, so a silence it was in counts to the return (#1272).
                ch.beat.exit(elapsed_s(origin));
                ch.target.ended(link.tick_s());
                // The brake below may not reach the board: it stays owed until a later STATUS shows the board stopped (#1425).
                stop.raise(StopCause::LinkLoss);
                // Best-effort brake-and-hold stop on loss or shutdown (0x00 resync + 10 ms drain). The port is let go right after:
                // no reply can answer it, so its outcome is its write (#1303).
                seq = seq.wrapping_add(1);
                let written = encode(&WireMsg::Power(PowerCmd {
                    seq,
                    action: PowerAction::Stop,
                    leg: None,
                }))
                .map_err(|e| e.0)
                .and_then(|bytes| {
                    port.write_resync_frame(&bytes, 20)
                        .map_err(|e| e.to_string())
                });
                let outcome = match written {
                    Ok(()) => {
                        thread::sleep(Duration::from_millis(10));
                        stop_owed::outcome(
                            StopCause::LinkLoss,
                            StopEnd::Taken,
                            format!("written as the link went down ({why}); no reply can come"),
                        )
                    }
                    Err(e) => stop_owed::outcome(
                        StopCause::LinkLoss,
                        StopEnd::Failed,
                        format!("not written as the link went down ({why}): {e}"),
                    ),
                };
                drain_offline(&mut ch, &mut cfg, &why);
                let _ = ch.rt_tx.push(SerialToRt {
                    link_up: false,
                    status: None,
                    held: false,
                });
                // The loss is said before its stop's outcome, as the Python link logs them (host/link/linksup.py `lose`: `lost`, then `stop`;
                // #1538): the stop is written first all the same, only the events are in the order of what happened to the link.
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: false,
                    reason: why,
                    lost,
                });
                let _ = ch.event_tx.push(outcome);
            }
            Err(why) => {
                drain_offline(&mut ch, &mut cfg, &why);
                let _ = ch.event_tx.push(IpcEvent::LinkState {
                    up: false,
                    reason: format!("handshake: {why}"),
                    lost: false,
                });
                sleep_interruptible(&shutdown, backoff_ms);
                backoff_ms = (backoff_ms * 2).min(RECONNECT_MAX_MS);
            }
        }
    }
}

/// An Enable waiting for its connection's status-clock anchor, and the `elapsed_s` second it is refused at.
pub(crate) type HeldEnable = Option<(IpcToSerial, f64)>;

const UNANCHORED_ENABLE: &str = "no STATUS of this connection on a readable link clock yet; the link clock (the emulator's clock file) must be readable first";

fn refuse_rpc(ch: &mut SerialChannels, rpc: &IpcToSerial, why: &str) {
    let _ = ch.event_tx.push(IpcEvent::Reply {
        id: ipc_id_of(rpc),
        ok: false,
        text: format!("refused: {why}"),
    });
}

fn ipc_id_of(rpc: &IpcToSerial) -> u64 {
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
fn take_local(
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
    q_ref: [Option<f32>; LEGS],
) {
    let bad = q_ref
        .iter()
        .flatten()
        .any(|v| !v.is_finite() || f64::from(*v).abs() > QREF_MAX);
    let (ok, text) = if bad {
        (
            false,
            format!("q_ref: each entry null or finite within +-{QREF_MAX:.3} rad"),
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

fn sleep_interruptible(shutdown: &AtomicBool, total_ms: u64) {
    let end = Instant::now() + Duration::from_millis(total_ms);
    while !shutdown.load(Ordering::Relaxed) && Instant::now() < end {
        thread::sleep(Duration::from_millis(20));
    }
}

/// How a connected link ended (`pump_connected`): the daemon shut it down, or the link was lost, and why. The loss is counted on this type,
/// not on the wording of its reason (#1535).
#[derive(Debug, Clone, PartialEq, Eq)]
enum Ended {
    Shutdown,
    Lost(String),
}

impl Ended {
    /// Counts a loss in `stats` (a shutdown is none) and gives the reason the host is told (`link_state`'s `reason`) and whether it was a loss.
    fn count(self, stats: &LinkStats) -> (String, bool) {
        match self {
            Self::Shutdown => ("shutdown".to_string(), false),
            Self::Lost(why) => {
                stats.lost();
                (why, true)
            }
        }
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
    power_stop_pending: &AtomicU64,
    ch: &mut SerialChannels,
    status_clock: &mut ClockModel,
    link: &mut LinkTime,
    silence: &mut Option<Silence>,
    first_stamp: f64,
    stop: &mut StopOwed,
    first_cfg: u32,
    held: &mut HeldEnable,
) -> Ended {
    let mut buf = [0u8; 4096];
    // The connected loop's STATUS counts (#1325): the last seq and its arrival on link time, and what of the decoder's counts is counted
    // (the handshake's, by the caller).
    let (mut status_seq, mut status_at) = (None, link.now());
    let mut counted = (dec.statuses, dec.bad);
    let mut imu_range = ImuRange::new();
    let mut st = ConnState {
        pending: HashMap::new(),
        pending_origins: HashMap::new(),
        last_rx: link.status_s(),
        last_cfg_sent: f64::NEG_INFINITY,
        board_cfg: Some(first_cfg),
        driving: false,
        last_fault: None,
        last_state: None,
        power_seqs: HashSet::new(),
        held: None,
        pending_motion: None,
        enable_seq: None,
    };
    let mut anchored = begin_status_clock(status_clock, link.now(), first_stamp);

    while !shutdown.load(Ordering::Relaxed) {
        if let Some(s) = silence.as_mut() {
            s.observe(true, elapsed_s(origin), &mut ch.event_tx);
        }
        // Recorded before the pass drains the port: a pass that stalls inside the drain leaves its record behind (#1272).
        ch.beat.pass(elapsed_s(origin));
        ch.beat.enter(Phase::Flush);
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
            anchored,
            held,
            link,
            stop,
        ) {
            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return Ended::Lost(why);
        }
        ch.beat.enter(Phase::Poll);
        let polled = port.poll_read(1);
        ch.beat.enter(Phase::Read);
        match polled {
            Ok(true) => match port.read_nonblock(&mut buf) {
                Ok(n) if n > 0 => {
                    // The receipt of this read: a HEALTH frame in it carries this time on the wall clock, the clock telemetry t_s is stamped with
                    // (protocol.rs `rx_s`, #1420). link.now() is plant time when a clock file is given, and the host's wall offset would count it twice (#1346).
                    let rx_s = link.wall_s();
                    let rx_link_s = link.now();
                    for msg in feed_counted(dec, &buf[..n], &ch.stats, &mut counted) {
                        let msg = match msg {
                            WireMsg::Status(s) => {
                                let rx_wall = elapsed_s(origin);
                                st.last_rx = link.status_s();
                                // Plant time, not the wall: the host's link clock holds it while the emulator is behind.
                                let rx_now = link.now();
                                // Its gap and the seqs skipped before it, a stale one too, on link time as the Python link counts them (#1325).
                                ch.stats.status_gap(
                                    rx_now - status_at,
                                    missed_between(status_seq, s.seq),
                                );
                                (status_seq, status_at) = (Some(s.seq), rx_now);
                                if let Some(e) = st.enable_seq
                                    && acked(s.ack, e)
                                {
                                    st.enable_seq = None;
                                    ch.stats.enable_acked();
                                }
                                anchor_or_sample(status_clock, &mut anchored, rx_now, s.status.now);
                                let stale_why = if s.status.now.is_finite() {
                                    stale_why(status_clock, rx_now, "drive")
                                } else {
                                    Some("STATUS too old to drive".to_string())
                                };
                                let stale = stale_why.is_some();
                                // A driving machine on a stale status cannot be held: the caller
                                // stops and drops all queued work before reconnecting.
                                if let Some(why) = stale_why
                                    && (st.driving
                                        || matches!(
                                            s.status.state,
                                            BoardState::On | BoardState::Enabling
                                        ))
                                {
                                    fail_pending(&mut st.pending, &mut ch.event_tx, &why);
                                    return Ended::Lost(why);
                                }
                                if !stale {
                                    if s.status.state != BoardState::On {
                                        ch.target.ended(rx_now);
                                    }
                                    st.driving = s.status.state == BoardState::On
                                        || s.status.drives.contains(&DriveState::On);
                                    stop.observe(s.status.state, &s.status.drives);
                                }
                                if let Some(ev) = maybe_resend_config(
                                    port,
                                    cfg,
                                    cfg.expected_crc(),
                                    &s,
                                    seq,
                                    rx_wall,
                                    &mut st.last_cfg_sent,
                                    &mut st.pending,
                                ) {
                                    let _ = ch.event_tx.push(ev);
                                }
                                WireMsg::Status(published_status(s, stale))
                            }
                            other => other,
                        };
                        if let WireMsg::AuxLine(a) = &msg {
                            imu_range.heard(&a.text);
                        }
                        handle_wire_msg(msg, cfg, ch, &mut st, rx_s, rx_link_s, stop);
                    }
                }
                Ok(_) => {}
                Err(e) => {
                    let why = format!("read: {e}");
                    fail_pending(&mut st.pending, &mut ch.event_tx, &why);
                    return Ended::Lost(why);
                }
            },
            Ok(false) => {}
            Err(e) => {
                let why = format!("poll: {e}");
                fail_pending(&mut st.pending, &mut ch.event_tx, &why);
                return Ended::Lost(why);
            }
        }
        let now = elapsed_s(origin);
        // An Enable the board did not answer while STATUS flows: the host declares the link lost (main's `lose(force_stop=enable)`, #1303),
        // as a STATUS silence does. The loss is judged before the expiry reports the reply timeout.
        let enable_unanswered = unanswered_enable(&st, now);
        expire_pending(&mut st.pending, now, &mut ch.event_tx);
        if enable_unanswered {
            let why = "no reply to power enable".to_string();
            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return Ended::Lost(why);
        }
        if imu_range.due(now)
            && let Err(why) = write_ask(port, seq)
        {
            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return Ended::Lost(why);
        }
        // On the board's time, not the wall (#1531): an emulator stopped for less than EMU_HANG is latency, as on Python.
        if link.status_s() - st.last_rx > cfg.link_timeout_s {
            let why = format!("STATUS silence > {:.0} ms", cfg.link_timeout_s * 1e3);
            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return Ended::Lost(why);
        }
    }
    Ended::Shutdown
}

/// Whether the Enable the daemon sent has passed its reply deadline with no answer (`expire_pending` would report a reply timeout for it).
fn unanswered_enable(st: &ConnState, now: f64) -> bool {
    st.enable_seq
        .and_then(|seq| st.pending.get(&seq))
        .is_some_and(|(_, deadline)| now >= *deadline)
}

/// The link reader's silence cut, in seconds: a silence this long is held
/// (its picture asked for) and reported by `link_watch`. The host's count of
/// link silences starts at 250 ms, so 40 ms keeps one source for both cuts (the
/// Python-era `STALL_S`).
pub(crate) const LINK_STALL_S: f64 = 0.040;

fn sample_status_clock(clock: &mut ClockModel, received: f64, stamp: f64) {
    if stamp < clock.now {
        *clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
    }
    clock.sample(received, stamp, None);
}

/// Starts a connection's status clock: re-anchored, as a fresh daemon starts it. The uplink minimum (`up`) only lowers as faster frames
/// arrive, so a baseline set on delayed first frames is corrected downward, and a later, more delayed frame still reads stale. A link clock
/// stepped between connections (a reopen, #1485) would otherwise leave `up` at the old offset: every status stale until the leak caught up.
/// Returns false when `link_now` is NaN (the emulator's clock file unreadable): the model is left empty until a readable frame anchors it,
/// and Enable and TARGET wait for that anchor.
fn begin_status_clock(clock: &mut ClockModel, link_now: f64, first_stamp: f64) -> bool {
    *clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
    sample_status_clock(clock, link_now, first_stamp);
    link_now.is_finite() && first_stamp.is_finite()
}

/// Anchors at the frame's own receipt when the connection has no anchor yet, so a board rebooted or a link clock stepped during an
/// outage is re-anchored (#1485); otherwise samples.
fn anchor_or_sample(clock: &mut ClockModel, anchored: &mut bool, rx_now: f64, stamp: f64) {
    if *anchored {
        sample_status_clock(clock, rx_now, stamp);
    } else {
        *anchored = begin_status_clock(clock, rx_now, stamp);
    }
}

fn status_is_stale(clock: &ClockModel, now: f64) -> bool {
    let age = now - (clock.now + clock.up);
    !age.is_finite() || age >= MOTION_READ_MAX_AGE_S
}

/// Why the last STATUS cannot be acted on (`act`: drive, enable) at link time `now`, None when it is fresh enough. A link time that could not
/// be read (NaN: the emulator's clock file, #1309) is stale as any old STATUS is, and the stop stays (#1485), but the reason names the clock:
/// the board was talking and its STATUS was fresh, only the clock it is judged on was unreadable (#1537). The wording is the engine's own for
/// the same failure (sp2-core `Abandon::LinkClockUnreadable`).
fn stale_why(clock: &ClockModel, now: f64, act: &str) -> Option<String> {
    if !now.is_finite() {
        return Some(format!(
            "{}: no STATUS can be judged fresh enough to {act}",
            Abandon::LinkClockUnreadable
        ));
    }
    status_is_stale(clock, now).then(|| format!("STATUS too old to {act}"))
}

/// A stale status goes to the host with no valid leg (qok 0) instead of being dropped: an Enable on those legs is refused
/// as having no valid position after a reset (host/machine/machine.py), and `rt-tick` does not count it as an on machine
/// (`qok == QOK_ALL`, sp2-core engine/tick.rs). A fresh status is unchanged.
fn published_status(mut s: StatusMsg, stale: bool) -> StatusMsg {
    if stale {
        s.qok = 0;
    }
    s
}

/// Decodes one read and counts its STATUS frames and rejects at once, before any of them is handled (#1325): a frame that ends the link
/// mid-read (a stale STATUS while driving) returns from the read's loop, and the connection's decoder goes with it, so a count taken after
/// the loop missed that read. `counted`: the decoder's (statuses, bad) already counted.
fn feed_counted(
    dec: &mut Decoder,
    bytes: &[u8],
    stats: &LinkStats,
    counted: &mut (u64, u64),
) -> Vec<WireMsg> {
    let msgs = dec.feed(bytes);
    stats.statuses(dec.statuses - counted.0);
    stats.bad(dec.bad - counted.1);
    *counted = (dec.statuses, dec.bad);
    msgs
}

#[allow(clippy::too_many_arguments)]
fn flush_outbound(
    port: &PortFd,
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
    let mut latest_target: Option<(f64, [f64; LEGS])> = None;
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
                match read_diag_log(port, wait_s, origin, shutdown) {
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

#[cfg(test)]
mod freshness_tests {
    use super::*;

    #[test]
    fn motion_budget_matches_firmware() {
        let header = include_str!("../../../../firmware/g474/core/fw_cfg.h");
        let define = |name: &str| {
            let prefix = format!("#define {name} ");
            header
                .lines()
                .find_map(|line| line.strip_prefix(prefix.as_str()))
                .and_then(|line| line.split_whitespace().next())
                .and_then(|value| value.parse::<f64>().ok())
        };
        assert_eq!(define("FW_READ_FRESH"), Some(MOTION_READ_MAX_AGE_S));
        assert_eq!(
            define("FW_USB_QUIET"),
            Some(sp2_core::engine::FW_USB_QUIET_S)
        );
    }

    #[test]
    fn age_includes_both_backlog_and_time_since_read() {
        let mut clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
        sample_status_clock(&mut clock, 0.0, 10.0);
        sample_status_clock(&mut clock, 0.09, 10.02);
        assert!(!status_is_stale(&clock, 0.09));
        assert!(status_is_stale(&clock, 0.13));
        // No clock reading (the link clock unreadable, #1309) is a stale status: its age is not finite.
        assert!(status_is_stale(&clock, f64::NAN));
        sample_status_clock(&mut clock, 13.0, 10.03);
        assert!(status_is_stale(&clock, 13.0));
    }

    /// A reconnect re-anchors the status clock: a link step of +0.2 s between connections leaves the new connection's statuses fresh, and a
    /// frame 0.15 s more delayed than the prompt ones is still stale (the re-anchor must not make a delayed frame look fresh).
    #[test]
    fn a_reconnect_re_anchors_the_status_clock_and_a_delayed_frame_stays_stale() {
        let mut clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
        // Connection 1: link time = board time - 10.0, prompt frames.
        begin_status_clock(&mut clock, 0.0, 10.0);
        for k in 1..20 {
            let stamp = 10.0 + k as f64 * 0.01;
            sample_status_clock(&mut clock, stamp - 10.0, stamp);
        }
        // Connection 2: the link clock stepped +0.2 s (link time = board time - 9.8).
        let stamp0 = 10.5;
        begin_status_clock(&mut clock, stamp0 - 9.8, stamp0);
        for k in 1..6 {
            let stamp = stamp0 + k as f64 * 0.01;
            sample_status_clock(&mut clock, stamp - 9.8, stamp);
            assert!(
                !status_is_stale(&clock, stamp - 9.8),
                "frame {k} after the reconnect is stale"
            );
        }
        // One frame 0.15 s later than its stamp says: stale.
        let stamp = stamp0 + 0.1;
        sample_status_clock(&mut clock, stamp - 9.8 + 0.15, stamp);
        assert!(status_is_stale(&clock, stamp - 9.8 + 0.15));
    }

    /// A connect on an unreadable link clock is unanchored and judges nothing fresh on the previous connection's model.
    #[test]
    fn a_reconnect_on_an_unreadable_link_clock_is_unanchored_and_judges_nothing_fresh() {
        let mut clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
        assert!(begin_status_clock(&mut clock, 0.0, 10.0));
        for k in 1..20 {
            let stamp = 10.0 + k as f64 * 0.01;
            sample_status_clock(&mut clock, stamp - 10.0, stamp);
        }
        assert!(!begin_status_clock(&mut clock, f64::NAN, 10.21));
        assert!(stale_why(&clock, 0.22, "enable").is_some());
    }

    /// After an unanchored connect, the first readable frame anchors: a board rebooted during the outage, with stamps past the old ones
    /// (so `sample_status_clock`'s reset does not fire) and another link offset, reads fresh from there, and a frame 0.15 s late reads stale.
    #[test]
    fn the_first_readable_frame_after_an_unanchored_connect_anchors_the_status_clock() {
        let mut clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
        let mut anchored = begin_status_clock(&mut clock, 0.0, 10.0);
        for k in 1..20 {
            let stamp = 10.0 + k as f64 * 0.01;
            anchor_or_sample(&mut clock, &mut anchored, stamp - 10.0, stamp);
        }
        anchored = begin_status_clock(&mut clock, f64::NAN, 12.0);
        assert!(!anchored);
        // The rebooted board: stamp 12.0 at link time 62.0, link = board + 50 (it was board - 10 before the outage).
        anchor_or_sample(&mut clock, &mut anchored, 62.0, 12.0);
        assert!(anchored);
        for k in 1..6 {
            let stamp = 12.0 + k as f64 * 0.01;
            anchor_or_sample(&mut clock, &mut anchored, stamp + 50.0, stamp);
            assert_eq!(stale_why(&clock, stamp + 50.0, "enable"), None, "frame {k}");
        }
        let stamp = 12.1;
        anchor_or_sample(&mut clock, &mut anchored, stamp + 50.0 + 0.15, stamp);
        assert!(stale_why(&clock, stamp + 50.0 + 0.15, "enable").is_some());
    }

    /// #1537: a STATUS judged at an unreadable link time is stale, and the reason names the clock; an old one is named as old.
    #[test]
    fn a_stale_reason_names_an_unreadable_clock_and_an_old_status_apart() {
        let mut clock = ClockModel::new(STATUS_CLOCK_RISE, f64::INFINITY);
        sample_status_clock(&mut clock, 0.0, 10.0);
        assert_eq!(stale_why(&clock, 0.01, "drive"), None);
        assert_eq!(
            stale_why(&clock, 0.13, "drive").as_deref(),
            Some("STATUS too old to drive")
        );
        let why = stale_why(&clock, f64::NAN, "enable").unwrap_or_default();
        assert!(
            why.starts_with("the link clock could not be read") && why.ends_with("to enable"),
            "{why}"
        );
    }

    fn status_msg(qok: u8) -> StatusMsg {
        StatusMsg {
            seq: 1,
            status: Status {
                t: [0.0; LEGS],
                q: [0.0; LEGS],
                state: BoardState::Off,
                drives: [DriveState::Off; LEGS],
                fault: None,
                clearable: false,
                now: 0.0,
                off: 0.0,
                back_mask: None,
            },
            fw: 0,
            cfg: 0,
            tgt: 0,
            ack: 0,
            qok,
        }
    }

    #[test]
    fn a_stale_status_is_published_with_no_valid_leg_and_a_fresh_one_is_unchanged() {
        assert_eq!(published_status(status_msg(QOK_ALL), true).qok, 0);
        assert_eq!(published_status(status_msg(QOK_ALL), false).qok, QOK_ALL);
    }

    /// A raw-log health report the ring has no room for is offered again on the next look (`observe_health`): that is a wait, not a
    /// loss, so it is not counted as a refused event (#1458).
    #[test]
    fn a_health_report_waiting_for_room_is_not_counted_as_a_lost_event() {
        use crate::event_tx::EventTx;
        let refused = Arc::new(std::sync::atomic::AtomicU64::new(0));
        let (tx, mut rx) = rtrb::RingBuffer::<IpcEvent>::new(1);
        let mut events = EventTx::new(tx, Arc::clone(&refused));
        let stats = Arc::new(RawStats::default());
        stats.dropped.store(5, Ordering::Relaxed);
        let mut silence = Silence {
            watch: QuietWatch::new(QUIET_LIMIT_S),
            health: HealthWatch::default(),
            stats,
        };
        // The ring's one slot is taken by an event nobody has read yet.
        events
            .push(IpcEvent::RawResumed)
            .unwrap_or_else(|_| unreachable!());
        let before = refused.load(Ordering::Relaxed);
        silence.observe_health(1.0, &mut events);
        silence.observe_health(1.1, &mut events);
        assert_eq!(
            refused.load(Ordering::Relaxed),
            before,
            "the report is waiting for room, not lost: nothing is counted"
        );
        assert!(matches!(rx.pop(), Ok(IpcEvent::RawResumed)));
        silence.observe_health(1.2, &mut events);
        assert!(
            matches!(rx.pop(), Ok(IpcEvent::RawDropped { dropped: 5 })),
            "once there was room the report was sent"
        );
        assert_eq!(refused.load(Ordering::Relaxed), before);
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::panic)]
pub(crate) mod offline_tests {
    use super::*;

    /// #1565: the link-up report names the board's accepted firmware and the expected one, so a pin incident shows in the host's log.
    #[test]
    fn the_connect_report_names_the_board_fw_and_the_expected_one() {
        assert_eq!(
            connected_reason(0x9902_286B, Some(0xA4D4_3B18)),
            "connected: board fw 0x9902286b, expected 0xa4d43b18"
        );
        assert_eq!(
            connected_reason(0x9902_286B, None),
            "connected: board fw 0x9902286b, expected none"
        );
    }

    use rtrb::RingBuffer;

    use crate::link_stats::LinkCounts;
    use crate::reader_history;

    const PENDING: u32 = 0xfeed_0001;

    fn config() -> SerialConfig {
        SerialConfig {
            device: String::new(),
            expected_fw: None,
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1, -1, 1, -1, 1, -1],
            turns: [0; LEGS],
            current: [3000; LEGS],
            q_ref: None,
            adoptable: vec![PENDING],
            link_timeout_s: 0.3,
        }
    }

    /// The serial thread's channel ends and the far ends a test drives: (channels, ipc producer, event consumer).
    pub(crate) fn channels() -> (
        SerialChannels,
        rtrb::Producer<IpcToSerial>,
        Consumer<IpcEvent>,
    ) {
        let (_rt_tx, rt_rx) = RingBuffer::new(8);
        let (ipc_tx, ipc_rx) = RingBuffer::new(8);
        let (to_rt_tx, _to_rt_rx) = RingBuffer::new(8);
        let (imu_tx, _imu_rx) = RingBuffer::new(8);
        let (event_tx, event_rx) = RingBuffer::new(8);
        let (beat, _stream) = reader_history::channel(Arc::new(AtomicU64::new(0)));
        let (target, _target_stream) = reader_history::channel(Arc::new(AtomicU64::new(0)));
        let ch = SerialChannels {
            rt_rx,
            ipc_rx,
            rt_tx: EventTx::new(to_rt_tx, Arc::new(std::sync::atomic::AtomicU64::new(0))),
            imu_tx: EventTx::new(imu_tx, Arc::new(std::sync::atomic::AtomicU64::new(0))),
            event_tx: EventTx::new(event_tx, Arc::new(std::sync::atomic::AtomicU64::new(0))),
            health_tx: Arc::new(DropOldestRing::new(
                4,
                Arc::new(std::sync::atomic::AtomicU64::new(0)),
            )),
            beat,
            target: TargetBeat::new(target),
            raw: None,
            stats: Arc::new(LinkStats::default()),
        };
        (ch, ipc_tx, event_rx)
    }

    fn reply(ev: &mut Consumer<IpcEvent>) -> (u64, bool, String) {
        match ev.pop() {
            Ok(IpcEvent::Reply { id, ok, text }) => (id, ok, text),
            other => panic!("no reply: {other:?}"),
        }
    }

    /// #1466: while the link is down the daemon still takes its own `adoptable` set (it writes nothing to the board), so a host that
    /// clears it in an outage is answered ok and the reconnect's handshake, which writes a CONFIG over a board CRC that is not adoptable
    /// (serial_handshake.rs), sees the cleared set. A command that needs the board is refused with the reason.
    #[test]
    fn an_adoptable_set_in_an_outage_is_taken_and_a_board_command_is_refused() {
        let (mut ch, mut ipc, mut ev) = channels();
        let mut cfg = config();
        ipc.push(IpcToSerial::Adoptable {
            ipc_id: 7,
            crcs: Vec::new(),
        })
        .unwrap();
        ipc.push(IpcToSerial::Fan {
            ipc_id: 8,
            level: 1,
        })
        .unwrap();
        drain_offline(&mut ch, &mut cfg, "link offline");
        assert_eq!(
            reply(&mut ev),
            (7, true, "adoptable: 0 config CRC(s)".to_string())
        );
        assert_eq!(
            reply(&mut ev),
            (8, false, "refused: link offline".to_string())
        );
        assert!(
            cfg.adoptable.is_empty(),
            "the outage left the old adoptable set in force"
        );
    }

    /// #1325: a TARGET the RT loop queued while no frame can be written is the host's TARGET not written, so it counts as dropped (the Python
    /// link's `dropped`); a stop on the same ring is no TARGET and counts nothing.
    #[test]
    fn targets_drained_in_an_outage_count_as_dropped() {
        let (mut ch, _ipc, _ev) = channels();
        let (mut rt_tx, rt_rx) = RingBuffer::new(8);
        ch.rt_rx = rt_rx;
        for k in 0..3 {
            rt_tx
                .push(RtToSerial::Target {
                    tag_s: f64::from(k),
                    q: [0.0; LEGS],
                })
                .unwrap();
        }
        rt_tx
            .push(RtToSerial::PowerStop(StopCause::LinkLoss.into()))
            .unwrap();
        drain_offline(&mut ch, &mut config(), "link offline");
        assert_eq!(
            ch.stats.counts(),
            LinkCounts {
                dropped: 3,
                ..LinkCounts::default()
            }
        );
    }

    /// #1303: an Enable with no reply by its deadline ends the link, as a STATUS silence does (main's `lose(force_stop=enable)`); a reboot or
    /// any other frame, and an Enable answered or not yet due, does not.
    #[test]
    fn an_unanswered_enable_past_its_deadline_is_a_lost_link_and_nothing_else_is() {
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: Some(PENDING),
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: Some(5),
        };
        st.pending.insert(5, (ReplyTo::Client(1), 1.0));
        assert!(!unanswered_enable(&st, 0.5), "not yet due");
        assert!(unanswered_enable(&st, 1.0), "due and unanswered");
        st.pending.remove(&5);
        assert!(!unanswered_enable(&st, 2.0), "answered: nothing pending");
        st.pending.insert(6, (ReplyTo::Client(2), 1.0));
        st.enable_seq = None;
        assert!(
            !unanswered_enable(&st, 2.0),
            "a reboot or any other frame is not an Enable"
        );
    }

    /// #1546: a STATUS that reports another state than the last read on the connection is a `board_state` event with that STATUS's state, drives
    /// and fault text. A STATUS that reports the same state is one only when its fault text is new and non-empty (see the next test). A state a
    /// few ms long (`enabling`) is told: the events are not sampled at the telemetry's 50 Hz.
    #[test]
    fn a_status_that_changes_the_boards_state_is_told_once_with_its_drives_and_fault() {
        let (mut ch, _ipc, mut ev) = channels();
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: Some(PENDING),
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        let mut owed = StopOwed::default();
        let mut cfg = config();
        let steps = [
            (BoardState::Off, DriveState::Off, None),
            (BoardState::Off, DriveState::Off, None), // the same state: no event
            (BoardState::Enabling, DriveState::Clearing, None),
            (BoardState::On, DriveState::On, None),
            (BoardState::On, DriveState::On, None),
            (
                BoardState::Fault,
                DriveState::Tripped,
                Some("leg 3: crank error"),
            ),
        ];
        for (state, drive, fault) in steps {
            let m = StatusMsg {
                seq: 1,
                status: Status {
                    t: [0.0; LEGS],
                    q: [0.0; LEGS],
                    state,
                    drives: [drive; LEGS],
                    fault: fault.map(str::to_string),
                    clearable: false,
                    now: 0.0,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 0,
                cfg: 0,
                tgt: 0,
                ack: 0,
                qok: 0x3F,
            };
            handle_wire_msg(
                WireMsg::Status(m),
                &mut cfg,
                &mut ch,
                &mut st,
                0.0,
                0.0,
                &mut owed,
            );
        }
        let mut told = Vec::new();
        while let Ok(e) = ev.pop() {
            if let IpcEvent::BoardState {
                state,
                drives,
                fault,
            } = e
            {
                told.push((state, drives, fault));
            }
        }
        let six = |w: &str| vec![w.to_string(); LEGS];
        assert_eq!(
            told,
            vec![
                ("off".to_string(), six("off"), None),
                ("enabling".to_string(), six("clearing"), None),
                ("on".to_string(), six("on"), None),
                (
                    "fault".to_string(),
                    six("tripped"),
                    Some("leg 3: crank error".to_string())
                ),
            ]
        );
    }

    /// The G474 rewrites its fault text while the state stays `fault`: each new non-empty text is a `board_state` event with the same state, the
    /// same text is none, and a text that clears is none (the host's row is for a text that appears).
    #[test]
    fn a_new_fault_text_under_the_same_state_is_told_and_an_unchanged_one_is_not() {
        let (mut ch, _ipc, mut ev) = channels();
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: Some(PENDING),
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        let mut owed = StopOwed::default();
        let mut cfg = config();
        let steps = [
            (Some("leg 3: crank error"), "first text in fault"),
            (Some("leg 3: crank error"), "same text: none"),
            (
                Some("leg 3: crank error; leg 1: 0x39 error"),
                "rewritten text: told",
            ),
            (
                Some("leg 3: crank error; leg 1: 0x39 error"),
                "same rewritten text: none",
            ),
            (None, "text cleared: none"),
            (Some("leg 3: crank error"), "text back after a clear: told"),
        ];
        for (fault, _) in steps {
            let m = StatusMsg {
                seq: 1,
                status: Status {
                    t: [0.0; LEGS],
                    q: [0.0; LEGS],
                    state: BoardState::Fault,
                    drives: [DriveState::Tripped; LEGS],
                    fault: fault.map(str::to_string),
                    clearable: false,
                    now: 0.0,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 0,
                cfg: 0,
                tgt: 0,
                ack: 0,
                qok: 0x3F,
            };
            handle_wire_msg(
                WireMsg::Status(m),
                &mut cfg,
                &mut ch,
                &mut st,
                0.0,
                0.0,
                &mut owed,
            );
        }
        let mut told = Vec::new();
        while let Ok(e) = ev.pop() {
            if let IpcEvent::BoardState { fault, .. } = e {
                told.push(fault);
            }
        }
        assert_eq!(
            told,
            vec![
                Some("leg 3: crank error".to_string()),
                Some("leg 3: crank error; leg 1: 0x39 error".to_string()),
                Some("leg 3: crank error".to_string()),
            ]
        );
    }

    /// One `flush_outbound` pass over the TARGETs `qs` the RT loop queued, on a pty a board would answer on (`TestPty`): `fresh` is whether
    /// the board's last STATUS is young enough to drive on, `stop` a stop due on this connection, `held` a host-silence hold, `dead` a board
    /// end closed before the pass (its writes fail). What the pass gave back, and the link's counts after it.
    fn flush_pass(
        qs: &[[f64; LEGS]],
        fresh: bool,
        stop: bool,
        held: bool,
        dead: bool,
    ) -> (Result<(), String>, LinkCounts) {
        let mut pty = crate::serial_port::TestPty::open();
        let port = PortFd::open(&pty.path, None).unwrap();
        if dead {
            pty.close_master();
        }
        let (mut ch, _ipc, _ev) = channels();
        let (mut rt_tx, rt_rx) = RingBuffer::new(8);
        ch.rt_rx = rt_rx;
        for (k, q) in qs.iter().enumerate() {
            rt_tx
                .push(RtToSerial::Target {
                    tag_s: k as f64,
                    q: *q,
                })
                .unwrap();
        }
        let origin = Instant::now();
        let mut link = LinkTime::new(origin, None);
        let mut clock = ClockModel::new(0.0, 0.0);
        // the last STATUS's place on link time: now, or far older than `MOTION_READ_MAX_AGE_S` (`status_is_stale`)
        (clock.now, clock.up) = (if fresh { link.now() } else { -10.0 }, 0.0);
        let mut owed = StopOwed::default();
        if stop {
            owed.raise(StopCause::Operator);
        }
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: link.status_s(),
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: Some(PENDING),
            driving: true,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: held.then_some(3),
            pending_motion: None,
            enable_seq: None,
        };
        let got = flush_outbound(
            &port,
            &mut config(),
            &mut 0,
            origin,
            &AtomicBool::new(false),
            &AtomicU64::new(0),
            &mut ch,
            &mut st,
            &clock,
            true,
            &mut None,
            &mut link,
            &mut owed,
        );
        drop(port);
        pty.close();
        (got, ch.stats.counts())
    }

    /// What one pass did with an Enable, a power command behind it, and a TARGET queued (`enable_pass`).
    #[derive(Debug, PartialEq)]
    struct EnablePass {
        held: bool,       // the Enable waits in `held`
        ring_left: usize, // RPCs left in the IPC ring
        replies: Vec<(u64, bool)>,
        enable_written: bool,
        targets_sent: u64,
    }

    /// One pass on a fresh model, the board holding the expected config (no other refusal applies); `held_since` puts the Enable in
    /// `held` already, with that many seconds to its deadline (negative: past it); `behind`, a command (id 8) queued after it;
    /// `stop`, an operator stop due on the pass.
    fn enable_pass(
        anchored: bool,
        held_since: Option<f64>,
        behind: Option<IpcToSerial>,
        stop: bool,
    ) -> EnablePass {
        let pty = crate::serial_port::TestPty::open();
        let port = PortFd::open(&pty.path, None).unwrap();
        let (mut ch, mut ipc, mut ev) = channels();
        let (mut rt_tx, rt_rx) = RingBuffer::new(8);
        ch.rt_rx = rt_rx;
        rt_tx
            .push(RtToSerial::Target {
                tag_s: 0.0,
                q: [0.0; LEGS],
            })
            .unwrap();
        let enable = IpcToSerial::Power {
            ipc_id: 7,
            action: PowerAction::Enable,
            leg: None,
        };
        let origin = Instant::now();
        let mut held: HeldEnable = None;
        match held_since {
            Some(left) => held = Some((enable, elapsed_s(origin) + left)),
            None => ipc.push(enable).unwrap(),
        }
        if let Some(rpc) = behind {
            ipc.push(rpc).unwrap();
        }
        let mut owed = StopOwed::default();
        if stop {
            owed.raise(StopCause::Operator);
        }
        let mut link = LinkTime::new(origin, None);
        let mut clock = ClockModel::new(0.0, 0.0);
        (clock.now, clock.up) = (link.now(), 0.0);
        let mut cfg = config();
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: link.status_s(),
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: Some(cfg.expected_crc()),
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        let got = flush_outbound(
            &port,
            &mut cfg,
            &mut 0,
            origin,
            &AtomicBool::new(false),
            &AtomicU64::new(0),
            &mut ch,
            &mut st,
            &clock,
            anchored,
            &mut held,
            &mut link,
            &mut owed,
        );
        assert!(got.is_ok(), "{got:?}");
        let mut replies = Vec::new();
        while let Ok(e) = ev.pop() {
            if let IpcEvent::Reply { id, ok, .. } = e {
                replies.push((id, ok));
            }
        }
        let out = EnablePass {
            held: held.is_some(),
            ring_left: ch.ipc_rx.slots(),
            replies,
            enable_written: st
                .pending
                .values()
                .any(|(to, _)| matches!(to, ReplyTo::Client(7))),
            targets_sent: ch.stats.counts().sent,
        };
        drop(port);
        pty.close();
        out
    }

    /// Unanchored: the Enable waits and no TARGET is written. Anchored: the held Enable is judged and written. Past its deadline, after any
    /// later command, or across an operator stop: it is refused and never written; the later command is not held up.
    #[test]
    fn an_unanchored_connection_holds_the_enable_alone_and_writes_no_target() {
        let unanchored = enable_pass(false, None, None, false);
        assert!(
            unanchored.held && !unanchored.enable_written,
            "{unanchored:?}"
        );
        assert_eq!(unanchored.targets_sent, 0);
        assert!(unanchored.replies.is_empty(), "{unanchored:?}");

        let anchored = enable_pass(true, Some(0.4), None, false);
        assert!(!anchored.held && anchored.enable_written, "{anchored:?}");
        assert_eq!(anchored.targets_sent, 1);

        let late = enable_pass(false, Some(-0.01), None, false);
        assert!(!late.held && !late.enable_written, "{late:?}");
        assert_eq!(late.replies, vec![(7, false)]);

        let power = |action| IpcToSerial::Power {
            ipc_id: 8,
            action,
            leg: None,
        };
        let origin = IpcToSerial::Origin {
            ipc_id: 8,
            turns: [0; LEGS],
        };
        for later in [
            power(PowerAction::Release),
            power(PowerAction::Stop),
            origin,
        ] {
            let what = format!("{later:?}");
            let behind = enable_pass(false, None, Some(later), false);
            assert_eq!(behind.ring_left, 0, "{what} waited behind the Enable");
            assert!(!behind.held && !behind.enable_written, "{what}: {behind:?}");
            assert!(behind.replies.contains(&(7, false)), "{what}: {behind:?}");
            if what.starts_with("Power") {
                assert!(!behind.replies.contains(&(8, false)), "{what}: {behind:?}");
            }
        }

        let stopped = enable_pass(false, Some(0.4), None, true);
        assert!(!stopped.held && !stopped.enable_written, "{stopped:?}");
        assert!(stopped.replies.contains(&(7, false)), "{stopped:?}");
    }

    /// #1533: every TARGET a pass takes off the RT ring is sent or counted dropped (the Python link's `dropped`), at each of the six places
    /// `flush_outbound` does not write one: the ones the pass's newest replaced, one a due stop went out in place of, a refusal on a stale
    /// STATUS, an encode failure, a write failure, and one held after a host silence.
    #[test]
    fn each_target_a_pass_does_not_write_counts_as_dropped() {
        let q = [0.0; LEGS];
        let mut bad = q;
        bad[2] = f64::NAN; // (a TARGET's q must be finite to encode)
        // (what it is called, the TARGETs queued, [fresh, stop, held, dead], what the pass gives back, (sent, dropped))
        type Case = (
            &'static str,
            Vec<[f64; LEGS]>,
            [bool; 4],
            Result<(), &'static str>,
            (u64, u64),
        );
        let cases: [Case; 6] = [
            (
                "replaced",
                vec![q; 3],
                [true, false, false, false],
                Ok(()),
                (1, 2),
            ),
            (
                "stop in its place",
                vec![q; 2],
                [true, true, false, false],
                Ok(()),
                (0, 2),
            ),
            (
                "stale STATUS",
                vec![q],
                [false, false, false, false],
                Err("STATUS too old to drive"),
                (0, 1),
            ),
            (
                "encode failure",
                vec![bad],
                [true, false, false, false],
                Err("expected finite"),
                (0, 1),
            ),
            (
                "write failure",
                vec![q],
                [true, false, false, true],
                Err("write TARGET"),
                (0, 1),
            ),
            (
                "held after a host silence",
                vec![q],
                [true, false, true, false],
                Ok(()),
                (0, 1),
            ),
        ];
        for (name, qs, [fresh, stop, held, dead], want, (sent, dropped)) in cases {
            let (got, c) = flush_pass(&qs, fresh, stop, held, dead);
            match (&got, want) {
                (Ok(()), Ok(())) => {}
                (Err(e), Err(start)) if e.contains(start) => {}
                _ => panic!("{name}: the pass gave {got:?}, not {want:?}"),
            }
            assert_eq!((c.sent, c.dropped), (sent, dropped), "{name}");
            assert_eq!(
                c.sent + c.dropped,
                qs.len() as u64,
                "{name}: a TARGET neither sent nor dropped"
            );
        }
    }

    /// #1325 review (rust-cut): a read's STATUS frames and rejects are counted when it is decoded, before any is handled, so a frame that
    /// ends the link mid-read cannot take its read's counts with it; a later read adds only its own.
    #[test]
    fn a_read_is_counted_when_it_is_decoded() {
        let status = |seq| {
            encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [0.0; LEGS],
                    q: [0.0; LEGS],
                    state: BoardState::On,
                    drives: [DriveState::On; LEGS],
                    fault: None,
                    clearable: false,
                    now: 1.0,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 1,
                cfg: PENDING,
                tgt: 0,
                ack: 0,
                qok: QOK_ALL,
            }))
            .unwrap()
        };
        let mut read = [status(1), status(2)].concat();
        read.extend_from_slice(&[0x07, 0x01, 0x02, 0x03, 0x00]); // a frame that is no frame: its CRC fails
        let (stats, mut dec) = (LinkStats::default(), Decoder::new());
        let mut counted = (dec.statuses, dec.bad);
        let msgs = feed_counted(&mut dec, &read, &stats, &mut counted);
        assert_eq!(msgs.len(), 2);
        let c = stats.counts();
        assert_eq!(
            (c.status, c.bad),
            (2, 1),
            "counted before the caller handles any frame"
        );
        feed_counted(&mut dec, &status(3), &stats, &mut counted);
        let c = stats.counts();
        assert_eq!((c.status, c.bad), (3, 1));
    }

    /// #1513: the host's reference is the daemon's own state too, taken while the link is down, so the reconnect's handshake CONFIG names
    /// it; one the CONFIG cannot carry is refused and the last good one kept.
    #[test]
    fn a_q_ref_in_an_outage_is_taken_and_one_the_config_cannot_carry_is_refused() {
        let (mut ch, mut ipc, mut ev) = channels();
        let mut cfg = config();
        let good = [Some(0.25), None, Some(-0.5), None, None, Some(0.0)];
        ipc.push(IpcToSerial::QRef {
            ipc_id: 3,
            q_ref: good,
        })
        .unwrap();
        ipc.push(IpcToSerial::QRef {
            ipc_id: 4,
            q_ref: [Some(f32::NAN); LEGS],
        })
        .unwrap();
        ipc.push(IpcToSerial::QRef {
            ipc_id: 5,
            q_ref: [None, Some((QREF_MAX * 1.01) as f32), None, None, None, None],
        })
        .unwrap();
        drain_offline(&mut ch, &mut cfg, "link offline");
        assert_eq!(reply(&mut ev), (3, true, "q_ref: 3 leg(s)".to_string()));
        for id in [4, 5] {
            let (got, ok, text) = reply(&mut ev);
            assert!(
                got == id && !ok && text.starts_with("q_ref: each entry null or finite"),
                "{got} {ok} {text}"
            );
        }
        assert_eq!(
            cfg.q_ref,
            Some(good),
            "the refused references replaced the good one"
        );
    }

    /// #1535: a shutdown is no loss, whatever its reason says; a lost link counts one and keeps its reason.
    #[test]
    fn a_shutdown_counts_no_loss_and_a_lost_link_counts_one() {
        let stats = LinkStats::default();
        assert_eq!(
            Ended::Shutdown.count(&stats),
            ("shutdown".to_string(), false)
        );
        assert_eq!(stats.counts().losses, 0);
        let why = "STATUS silence > 500 ms".to_string();
        assert_eq!(Ended::Lost(why.clone()).count(&stats), (why, true));
        assert_eq!(stats.counts().losses, 1);
    }

    /// #1466, observe-always-open: while a handshake waits on a silent board, the daemon answers its clients. A request it takes locally
    /// (`adoptable` writes nothing to the board) is answered within 200 ms, not after the handshake's 3 s budget.
    #[test]
    #[allow(clippy::expect_used)]
    fn an_ipc_request_is_answered_during_a_handshake_on_a_silent_board() {
        let pty = crate::serial_port::TestPty::open();
        let path = pty.path.clone();
        // The port and the channels hold the raw tap (an Rc): the handshake's thread opens and builds them, and sends back only the
        // event consumer.
        let (events_out, events_in) = std::sync::mpsc::channel();
        let handshake_thread = std::thread::spawn(move || {
            let port = crate::serial_port::PortFd::open(&path, None).expect("open the pty");
            let (mut ch, mut ipc_tx, ev_rx) = channels();
            let mut cfg = config();
            ipc_tx
                .push(IpcToSerial::Adoptable {
                    ipc_id: 77,
                    crcs: Vec::new(),
                })
                .expect("queue the request");
            events_out.send(ev_rx).expect("send the event consumer");
            crate::serial_handshake::handshake(
                &port,
                &mut ch,
                &mut cfg,
                &mut Decoder::new(),
                &mut 0,
                &mut crate::serial_handshake::ProbeSeqs::default(),
                Instant::now(),
                &AtomicBool::new(false),
            )
            .is_err()
        });
        let mut ev_rx = events_in.recv().expect("the event consumer");
        let asked = Instant::now();
        let mut answered = false;
        while asked.elapsed() < std::time::Duration::from_millis(200) {
            if let Ok(IpcEvent::Reply { id: 77, .. }) = ev_rx.pop() {
                answered = true;
                break;
            }
        }
        assert!(
            answered,
            "the request was not answered within 200 ms of a handshake waiting on a silent board"
        );
        assert!(
            handshake_thread.join().expect("the handshake thread"),
            "a silent board fails the handshake"
        );
        drop(pty);
    }
}
