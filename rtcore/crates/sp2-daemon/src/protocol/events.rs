use serde::{Deserialize, Serialize};
use sp2_core::AXES;
use sp2_core::wire::{BUSES, FollowDiag, HealthMsg};

/// One HEALTH frame of the G474 (IpcEvent::Health, #1346 A3): the board's counters and tails as the host reads them. The field names are
/// wire.HealthMsg's (host/base/linkvocab.py), so the host's `HealthFeed.take` decodes the event as it decodes a frame it reads itself. Lists are
/// JSON arrays; `fan` and `mpwr` are objects; `ambiguous` is in radians, as host/link/wirehealth.py decodes it.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HealthEvent {
    pub seq: u16,
    pub f5_deferred: u32,
    pub f5_clipped: u32,
    pub stray: u32,
    pub bad_crc: u32,
    pub tx_refused: u32,
    pub tec: [u8; BUSES],
    pub rec: [u8; BUSES],
    pub asks: [u32; AXES],
    pub misses: [u32; AXES],
    pub skips: [u32; AXES],
    pub slips: [u32; AXES],
    pub giveups: [u32; AXES],
    pub reset: Option<u8>,
    pub up_ms: Option<u32>,
    pub turns: Option<[i16; AXES]>,
    pub turns_crc: Option<u32>,
    pub aux: Option<[u32; 7]>,
    pub fan: Option<FanEvent>,
    pub mpwr: Option<MpwrEvent>,
    pub ambiguous: Option<[Option<f64>; AXES]>,
    pub down: Option<[u32; 4]>,
    pub quiet: Option<(u32, u8, u16)>,
    pub tgt: Option<[u32; 3]>,
    /// The daemon's own counts at the moment the ipc thread sends this frame (#1675), stamped by `HealthEvent::stamped`:
    /// telemetry snapshots the rt thread's ring had no room for since the daemon started, and certified tube targets dropped
    /// for want of room (`TickOutput::tube_overflow`). Not board fields: the host reads them as the daemon's, never as the
    /// G474's counters.
    pub telem_dropped: u64,
    pub tube_overflow: u64,
    /// The receipt on the daemon's wall clock (wall s: the clock telemetry `t_s` is stamped with, rt_loop.rs), read by serial-io with the serial
    /// bytes that carried the frame. The host's liveness and silence read the link-time receipt (`rx_link_s`); this one is kept for the
    /// wall-clock record. A receipt that is not finite goes out as null, which the host refuses.
    pub rx_s: f64,
    /// The receipt on link time (the clock telemetry `link_s` is stamped with). The host maps it with the link offset (`_link_off`), which
    /// is the mapping that lands on the host clock on SIM as on REAL. NaN when the emulator's clock file is unreadable; that goes out as null.
    pub rx_link_s: f64,
}

/// The fan's tail of a HEALTH frame (FanState: `seq` is 0 there).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FanEvent {
    pub seq: u16,
    pub level: u16,
    pub pm: u16,
    pub duty: u16,
    pub kick: bool,
}

/// The motor supply's tail of a HEALTH frame (MpwrState: `seq` is 0 there).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MpwrEvent {
    pub seq: u16,
    pub on: bool,
    pub ms: u32,
    pub dwell_ms: u16,
}

impl HealthEvent {
    /// The event for one decoded HEALTH frame, received at `rx_s` (wall s). The ambiguity goes from tenths of a degree (the wire) to radians
    /// (the host's decode).
    pub fn of(h: &HealthMsg, rx_s: f64, rx_link_s: f64) -> Self {
        Self {
            seq: h.seq,
            f5_deferred: h.f5_deferred,
            f5_clipped: h.f5_clipped,
            stray: h.stray,
            bad_crc: h.bad_crc,
            tx_refused: h.tx_refused,
            tec: h.tec,
            rec: h.rec,
            asks: h.asks,
            misses: h.misses,
            skips: h.skips,
            slips: h.slips,
            giveups: h.giveups,
            reset: h.reset,
            up_ms: h.up_ms,
            turns: h.turns,
            turns_crc: h.turns_crc,
            aux: h.aux,
            fan: h.fan.map(|f| FanEvent {
                seq: f.seq,
                level: f.level,
                pm: f.pm,
                duty: f.duty,
                kick: f.kick,
            }),
            mpwr: h.mpwr.map(|m| MpwrEvent {
                seq: m.seq,
                on: m.on,
                ms: m.ms,
                dwell_ms: m.dwell_ms,
            }),
            ambiguous: h
                .ambiguous
                .map(|a| a.map(|d| d.map(|t| (f64::from(t) / 10.0).to_radians()))),
            down: h.down,
            quiet: h.quiet,
            tgt: h.tgt,
            telem_dropped: 0,
            tube_overflow: 0,
            rx_s,
            rx_link_s,
        }
    }

    /// This frame with the daemon's drop counts as of now (#1675): stamped by the ipc thread as it sends, so each HEALTH frame
    /// the host reads carries the totals at its sending, not at its receipt.
    pub fn stamped(mut self, telem_dropped: u64, tube_overflow: u64) -> Self {
        self.telem_dropped = telem_dropped;
        self.tube_overflow = tube_overflow;
        self
    }
}

/// A follow fault's diagnosis (FDIAG, #1866) as the host reads it: `sp2_core::wire::FollowDiag`'s fields, times in G474 s, angles in crank
/// degrees, a NaN as null, each register's bytes in hex. The host makes the log's row (host/link/linkwatch.py `diag_of`, `diag_row`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FollowDiagEvent {
    pub n: u16,
    pub leg: u8,
    pub end: u8,
    pub hold: u8,
    pub t: Option<f64>,
    pub done: Option<f64>,
    pub command: Option<f64>,
    pub read: Option<f64>,
    pub origin: Option<f64>,
    pub reads: Vec<DiagReadEvent>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiagReadEvent {
    pub code: u8,
    pub asked: Option<f64>,
    pub answered: Option<f64>,
    pub data: String,
}

impl From<&FollowDiag> for FollowDiagEvent {
    fn from(d: &FollowDiag) -> Self {
        let some = |v: f64| v.is_finite().then_some(v);
        Self {
            n: d.n,
            leg: d.leg,
            end: d.end,
            hold: d.hold,
            t: some(d.t),
            done: some(d.done),
            command: some(d.command),
            read: some(d.read),
            origin: some(d.origin),
            reads: d
                .reads
                .iter()
                .map(|r| DiagReadEvent {
                    code: r.code,
                    asked: some(r.asked),
                    answered: some(r.answered),
                    data: r.data.iter().map(|b| format!("{b:02x}")).collect(),
                })
                .collect(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum IpcEvent {
    Reply {
        id: u64,
        ok: bool,
        text: String,
    },
    /// Outcome of a steady CONFIG that no client waits on (`serial_handshake::ReplyTo::Steady`): its REPLY,
    /// or ok false when it was not written or no REPLY came in time. The host logs it (rule 13).
    ConfigReply {
        seq: u16,
        ok: bool,
        text: String,
    },
    /// How a stop the daemon wrote to the board ended (`stop_owed::outcome`, #1303): `cause` names who decided it (`StopCause::as_str`);
    /// `ok` when the board took it, `refused` when it answered with a refusal, neither when it was not written or no reply came; `text`
    /// says which, with the board's words. Sent where the stop is written when no reply can follow, else where its reply (or the reply's
    /// absence) is known. One that no client was connected to hear goes to the next client (ipc.rs `Held`).
    StopOutcome {
        cause: String,
        ok: bool,
        refused: bool,
        text: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        token: Option<u64>,
    },
    AuxLine {
        seq: u16,
        text: String,
        /// Serial receipt on the same link clock as tape samples and HEALTH.
        #[serde(default)]
        rx_link_s: Option<f64>,
    },
    /// The link to the board came up, or is down (`reason`). `lost`: this down report ends a connection that was up, the loss the daemon
    /// counts (`LinkStats::lost`; not a shutdown), which the host logs as the Python link does (`lost`, #1538). A one-shot event: one
    /// pushed before a client connected is not heard, so the host cannot tell the edge from the reports alone.
    LinkState {
        up: bool,
        reason: String,
        #[serde(default)]
        lost: bool,
    },
    MotorSupply {
        on: bool,
    },
    /// The G474's HEALTH frame (10 Hz): the host's view of the board's counters and tails (HealthEvent, #1346 A3).
    Health(Box<HealthEvent>),
    /// What the board read of a drive that stopped following F5 (#1866). The board sends the same one (`n`, `t`) again while its fault stands.
    FollowDiag(Box<FollowDiagEvent>),
    BoardFault {
        fault: Option<String>,
    },
    /// The board's state changed on a STATUS read in steady state, or the fault text became a new non-empty one under the same state (`board_state`,
    /// #1546): the state it reports now, the drives and the fault text of that same STATUS. The first STATUS of a connection reports its state too:
    /// the host, which keeps the state it last saw across connections, decides whether that is a change. Told on the change, not sampled: a state
    /// that lasts a few ms (`enabling`) is told.
    BoardState {
        state: String,
        drives: Vec<String>,
        fault: Option<String>,
    },
    Trip {
        reason: String,
    },
    /// The engine abandoned the motion in hand (`mode`: Trajectory or PoseStream, as the telemetry's mode kinds) for `reason` (#1525): the host
    /// ends its move `dropped` with it.
    MotionAbandoned {
        reason: String,
        mode: String,
        /// The id the host loaded the dropped trajectory under (`load_trajectory`); null for a stream. The host ends only that
        /// trajectory's move (host/served/realwatch.py `daemon_dropped`).
        traj_id: Option<u64>,
    },
    /// The commanded pose left the tube of certified stream targets (`tube_exit`, #1539): the first tick of an excursion, the pose it stood at and
    /// its distance (mm, the certificate's ball metric) from the chain; the telemetry's `tube_exits` counts every tick outside.
    TubeExit {
        pose: [f64; AXES],
        dist_mm: f64,
    },
    /// The moving-gyro alarm, driven, has been blind for `blind_s` (since link time `since_link_s`): told once per blind. `state` is the
    /// telemetry's `gyro_state` code of the cause (`GyroState::code`), which the host names (`GYRO_STATES`).
    GyroBlind {
        state: u64,
        since_link_s: f64,
        blind_s: f64,
    },
    /// A silence of the link reader (`link_watch`, #1272): `ms` from the reader's last pass before it to the pass that ends it (or to its
    /// exit), or, when `open`, to the watch's look while it still goes on at OPEN_S. `blind_ms`: how long the watch had not looked before
    /// this report. The counters are the daemon's over the silence, from the look before its first pass. `phase` is the phase the reader
    /// was in when the watch held the silence; None where the watch never held it, as the phase is then not known. `core_wait_ms` is
    /// None where the kernel does not say.
    ThreadStall {
        thread: String,
        ms: f64,
        open: bool,
        blind_ms: f64,
        majflt: u64,
        csw: u64,
        core_wait_ms: Option<f64>,
        phase: Option<String>,
    },
    /// A run gap of the daemon (`link_watch` RunGap, #1303): its watch thread woke `ms` later than its period, at least RUN_GAP_S, so for
    /// that long the OS ran none of its work it could see (the host logs it as `process_stall`, the Python hub's own). The counters are
    /// the daemon's over the gap; `core_wait_ms` is the time it waited for a core (None where the kernel does not say): near `ms`, the
    /// machine's other load held it off.
    ProcessStall {
        ms: f64,
        majflt: u64,
        csw: u64,
        core_wait_ms: Option<f64>,
    },
    /// The silence of the link reader reached HOLD_S: the host asks for the machine's picture, once per silence (#1272).
    ThreadHold {
        thread: String,
        phase: String,
    },
    Fatal {
        reason: String,
    },
    /// A raw log segment opened: its anchor (`rawlog::RawAnchor`). `t` is null where the link clock was unreadable.
    RawSegment {
        segment: u64,
        t: Option<f64>,
        wall: f64,
        mono: f64,
        scale: Option<f64>,
    },
    /// The raw log has been silent for `for_s` seconds while the link is up (`rawlog::QuietWatch`).
    RawSilent {
        for_s: f64,
    },
    /// The silence of the raw log ended: bytes were appended again, or the link went down.
    RawResumed,
    /// Telemetry frames this client did not get because its socket or the IPC thread was behind: the running total for the
    /// session, at most once a second, sent once the queue has room (`client_out::ClientOut`, #1328).
    TelemetryDropped {
        dropped: u64,
    },
    /// Tape samples (800 Hz) the daemon dropped since this client connected because its tape ring was full: the running total, at most
    /// once a second, sent once the queue has room. The ring holds 2048 samples, about 2.56 s; a client that stops reading for longer
    /// than that, and whose queue is half full of tape, leaves a gap in the tape that this event names (#1328).
    TapeDropped {
        dropped: u64,
    },
    /// One-shot events (`LinkState`, `Reply`, `BoardFault`, ...) the daemon's serial thread, rt thread or link watch could not queue because
    /// the ring to the IPC thread was full: the running total since this client connected, at most once a second, sent once the queue has
    /// room (`event_tx::EventTx`, #1458). A reply that never arrives may be one of them.
    EventsDropped {
        dropped: u64,
    },
    /// Records the raw log did not write (its ring was full, or it had stopped): the running total, at most once a second
    /// (`rawlog::HealthWatch`, #1445).
    RawDropped {
        dropped: u64,
    },
    /// The raw log stopped writing, once: how many write errors, the records dropped so far, and the first error.
    RawFailed {
        errors: u64,
        dropped: u64,
        reason: String,
    },
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use std::collections::BTreeSet;

    use super::*;
    use sp2_core::wire::{DiagRead, FanState, MpwrState};

    /// The host matches `board_state` (host/rtclient/eventrows.py `board_state`): the word and the fields are the wire (#1546).
    #[test]
    fn a_board_state_goes_out_with_its_drives_and_fault() {
        let v = serde_json::to_value(IpcEvent::BoardState {
            state: "fault".into(),
            drives: vec!["on".into(), "tripped".into()],
            fault: Some("leg 2: stall".into()),
        })
        .expect("serializes");
        assert_eq!(v["event"], "board_state");
        assert_eq!(v["state"], "fault");
        assert_eq!(v["drives"], serde_json::json!(["on", "tripped"]));
        assert_eq!(v["fault"], "leg 2: stall");
    }

    /// The event's golden shape: its keys are the host's HealthMsg fields plus the tag, the two receipts, and the daemon's two
    /// drop counts (#1675). tests/test_rtclient_health.py reads the same file.
    const GOLDEN: &str = include_str!("../../../../../tests/fixtures/ipc_health_event.json");

    fn frame() -> HealthMsg {
        HealthMsg {
            seq: 7,
            f5_deferred: 1,
            f5_clipped: 2,
            stray: 3,
            bad_crc: 4,
            tx_refused: 5,
            tec: core::array::from_fn(|i| [6, 7][i]),
            rec: core::array::from_fn(|i| [8, 9][i]),
            asks: [10; AXES],
            misses: [11; AXES],
            skips: [12; AXES],
            slips: [13; AXES],
            giveups: [14; AXES],
            reset: Some(3),
            up_ms: Some(500),
            turns: Some(core::array::from_fn(|i| [1, -2, 3, 0, 0, 0][i])),
            turns_crc: Some(0xBEEF),
            aux: Some([1, 2, 3, 4, 5, 6, 7]),
            fan: Some(FanState {
                seq: 0,
                level: 500,
                pm: 480,
                duty: 470,
                kick: false,
            }),
            mpwr: Some(MpwrState {
                seq: 0,
                on: true,
                ms: 1200,
                dwell_ms: 0,
            }),
            ambiguous: Some(core::array::from_fn(|i| {
                [None, Some(15), None, None, None, None][i]
            })),
            down: Some([0, 1, 0, 2]),
            quiet: Some((3, 1, 250)),
            tgt: Some([4, 0, 1]),
        }
    }

    fn keys(v: &serde_json::Value) -> BTreeSet<String> {
        v.as_object().expect("an object").keys().cloned().collect()
    }

    #[test]
    fn a_health_event_has_the_host_fields_and_the_ambiguity_in_radians() {
        let v = serde_json::to_value(IpcEvent::Health(Box::new(HealthEvent::of(
            &frame(),
            2.5,
            1.5,
        ))))
        .expect("serializes");
        let golden: serde_json::Value = serde_json::from_str(GOLDEN).expect("the golden parses");
        assert_eq!(keys(&v), keys(&golden));
        assert_eq!(v["event"], "health");
        assert_eq!(v["rx_s"], 2.5);
        assert_eq!(v["rx_link_s"], 1.5);
        assert_eq!(v["quiet"], serde_json::json!([3, 1, 250]));
        assert_eq!(v["fan"]["kick"], false);
        assert_eq!(v["mpwr"]["dwell_ms"], 0);
        assert!(v["ambiguous"][0].is_null());
        let rad = v["ambiguous"][1].as_f64().expect("a delta");
        assert!((rad - 1.5_f64.to_radians()).abs() < 1e-12, "{rad}");
    }

    /// The event's golden shape (#1866); tests/test_linkwatch.py makes the log's row from the same file.
    #[test]
    fn a_follow_diag_event_carries_every_register_and_null_for_what_never_happened() {
        let read = |code, asked, answered, data: &[u8]| DiagRead {
            code,
            asked,
            answered,
            data: data.to_vec(),
        };
        let d = FollowDiag {
            n: 2,
            leg: 4,
            end: 2,
            hold: 1,
            t: 12.5,
            done: 12.625,
            command: 12.5,
            read: 10.25,
            origin: 10.125,
            reads: vec![
                read(0x39, 12.53125, 12.546875, &[0xFF, 0xFF, 0xEC, 0x00]),
                read(0x35, 12.5625, 12.578125, &[0, 0, 0, 0, 0x12, 0x34]),
                read(0x32, 12.59375, f64::NAN, &[]),
                read(0x90, f64::NAN, f64::NAN, &[]),
            ],
        };
        let v =
            serde_json::to_value(IpcEvent::FollowDiag(Box::new((&d).into()))).expect("serializes");
        let golden = include_str!("../../../../../tests/fixtures/ipc_follow_diag_event.json");
        let golden: serde_json::Value = serde_json::from_str(golden).expect("the golden parses");
        assert_eq!(v, golden);
    }

    #[test]
    fn a_health_frame_keeps_its_receipt_on_the_wall_clock() {
        let v = serde_json::to_value(HealthEvent::of(&frame(), 2.0, 1.0)).expect("serializes");
        assert_eq!(v["rx_s"], 2.0);
        assert_eq!(v["rx_link_s"], 1.0);
        let unreadable = serde_json::to_value(HealthEvent::of(&frame(), f64::NAN, f64::NAN))
            .expect("serializes");
        assert!(
            unreadable["rx_s"].is_null(),
            "a receipt that is not finite goes out as null, which the host refuses"
        );
        assert!(
            unreadable["rx_link_s"].is_null(),
            "a link receipt that is not finite goes out as null, which the host reads as untimed"
        );
    }

    /// #1420: a consumer stalled past the health ring's 64 slots gets the newest 64 frames (a full ring drops its oldest and counts it), so
    /// the last frame, with the G474's latest latched ambiguity, is never the one lost. Each keeps its own receipt, so the backlog reads as
    /// old as it waited, never as the current state.
    #[test]
    fn a_stalled_consumer_gets_each_frame_with_its_own_receipt() {
        let refused = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
        let ring = crate::health_ring::DropOldestRing::new(
            crate::health_ring::HEALTH_SLOTS,
            std::sync::Arc::clone(&refused),
        );
        for i in 0..70 {
            ring.push(HealthEvent::of(
                &frame(),
                f64::from(i) * 0.1,
                f64::from(i) * 0.1,
            ));
        }
        let receipts: Vec<f64> = std::iter::from_fn(|| ring.pop())
            .map(|ev| ev.rx_s)
            .collect();
        assert_eq!(
            receipts.len(),
            64,
            "the ring holds its 64 slots, the newest frames"
        );
        assert_eq!(
            refused.load(std::sync::atomic::Ordering::Relaxed),
            6,
            "each of the 6 oldest frames evicted is counted"
        );
        assert!(
            (receipts[0] - 0.6).abs() < 1e-9 && (receipts[63] - 6.9).abs() < 1e-9,
            "{receipts:?}"
        );
    }
}
