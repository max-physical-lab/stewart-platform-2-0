use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

use crate::client_out::ClientOut;
use crate::protocol::*;
use crate::rawlog::RawAnchor;
use crate::serial_io::IpcToSerial;

use super::{ANCHOR_BATCH_MAX, AnchorCursor, Held, IpcChannels, StopWaiters, TAPE_BATCH_MAX};

pub(super) fn forward_serial(
    out: &mut ClientOut,
    id: u64,
    rpc: IpcToSerial,
    ch: &mut IpcChannels,
) -> bool {
    if ch.serial_tx.push(rpc).is_err() {
        return send_event(
            out,
            &IpcEvent::Reply {
                id,
                ok: false,
                text: "serial RPC queue full".to_string(),
            },
        );
    }
    true
}

/// Tells the client the anchors of the segments it has not heard, at most [`ANCHOR_BATCH_MAX`] a pass.
pub(super) fn send_anchors(
    out: &mut ClientOut,
    ch: &IpcChannels,
    cursor: &mut AnchorCursor,
) -> bool {
    ch.raw_anchors.since(cursor.next, &mut cursor.buf);
    for a in cursor.buf.iter().take(ANCHOR_BATCH_MAX) {
        if !send_event(out, &anchor_event(a)) {
            return false;
        }
        cursor.next = a.segment + 1;
    }
    true
}

/// The event of an anchor. A link time or scale the clock could not read is null (non-finite numbers serialize as null).
pub(super) fn anchor_event(a: &RawAnchor) -> IpcEvent {
    let finite = |x: f64| x.is_finite().then_some(x);
    IpcEvent::RawSegment {
        segment: a.segment,
        t: finite(a.t),
        wall: a.wall,
        mono: a.mono,
        scale: finite(a.scale),
    }
}

/// How much tape the rt thread dropped since a client connected, and how much of that the client was told.
/// What this client is told it lost to a full ring: the tape samples and the one-shot events.
pub(super) struct Drops {
    tape: DropReport,
    events: DropReport,
}

impl Drops {
    pub(super) fn new(ch: &IpcChannels) -> Self {
        Self {
            tape: DropReport::new(ch.tape_dropped.load(Ordering::Relaxed)),
            events: DropReport::new(ch.events_refused.load(Ordering::Relaxed)),
        }
    }
}

struct DropReport {
    base: u64,
    reported: u64,
    last_report: Option<Instant>,
}

impl DropReport {
    fn new(total_at_connect: u64) -> Self {
        Self {
            base: total_at_connect,
            reported: 0,
            last_report: None,
        }
    }

    /// The running total since connect, when it grew since the last report and the last report is a second old.
    fn due(&mut self, total: u64, now: Instant) -> Option<u64> {
        let dropped = total.saturating_sub(self.base);
        let old_enough = self
            .last_report
            .is_none_or(|t| now.duration_since(t) >= Duration::from_secs(1));
        if dropped <= self.reported || !old_enough {
            return None;
        }
        self.reported = dropped;
        self.last_report = Some(now);
        Some(dropped)
    }
}

/// Moves what the daemon has for this client into its queue. False: something that must not be lost did not fit; the session ends
/// (`out.gone()` says why). Only telemetry and the tape are ever dropped for a slow client, and both are counted and told to it
/// (`TelemetryDropped`, `TapeDropped`); an event the daemon's own threads found their ring full for is counted and told too
/// (`EventsDropped`).
pub(super) fn flush_to_client(
    ch: &mut IpcChannels,
    tape_buf: &mut Vec<u8>,
    anchors: &mut AnchorCursor,
    drops: &mut Drops,
    out: &mut ClientOut,
    held: &mut Held,
    stops: &mut StopWaiters,
) -> bool {
    if !send_anchors(out, ch, anchors) {
        return false;
    }
    while let Ok(ev) = ch.ser_event_rx.pop() {
        let answer = match &ev {
            IpcEvent::StopOutcome {
                token: Some(token),
                ok,
                text,
                ..
            } => stops.ids.remove(token).map(|(id, _)| IpcEvent::Reply {
                id,
                ok: *ok,
                text: text.clone(),
            }),
            _ => None,
        };
        if !send_event(out, &ev) {
            // A stop's outcome this client could not take is the next client's (`Held`).
            held.keep(ev);
            return false;
        }
        if let Some(answer) = answer
            && !send_event(out, &answer)
        {
            return false;
        }
    }
    // HEALTH is state, not a record: while the queue has no room a frame stays in its ring, which drops its own oldest (DropOldestRing).
    // Sent with its receipt (protocol.rs `rx_s`): a frame the ring held while the client was away reads as old as its wait (#1420).
    while out.has_room() {
        let Some(ev) = ch.health_rx.pop() else { break };
        // The daemon's own drop counts ride each HEALTH frame (#1675): stamped at sending, so the host reads the totals as of
        // this frame, not as of its receipt.
        let ev = ev.stamped(
            ch.telem_dropped.load(Ordering::Relaxed),
            ch.tube_overflow.load(Ordering::Relaxed),
        );
        if !send_event(out, &IpcEvent::Health(Box::new(ev))) {
            return false;
        }
    }
    while let Ok(ev) = ch.rt_event_rx.pop() {
        if !send_event(out, &ev.into_ipc()) {
            return false;
        }
    }
    while let Ok(ev) = ch.watch_event_rx.pop() {
        if !send_event(out, &ev) {
            return false;
        }
    }
    // Each one, so that a snapshot a newer one replaces unsent is counted, whichever of the two threads was late.
    while let Ok(snap) = ch.telem_rx.pop() {
        out.push_telemetry(&snap.to_bytes());
    }
    if let Some(dropped) = out.take_drop_report(Instant::now())
        && !send_event(out, &IpcEvent::TelemetryDropped { dropped })
    {
        return false;
    }
    if out.has_room()
        && let Some(dropped) = drops
            .tape
            .due(ch.tape_dropped.load(Ordering::Relaxed), Instant::now())
        && !send_event(out, &IpcEvent::TapeDropped { dropped })
    {
        return false;
    }
    if out.has_room()
        && let Some(dropped) = drops
            .events
            .due(ch.events_refused.load(Ordering::Relaxed), Instant::now())
        && !send_event(out, &IpcEvent::EventsDropped { dropped })
    {
        return false;
    }
    // The tape is recorded data, not telemetry: it stays in its ring until the queue has room for it. A ring that fills meanwhile (a
    // client stalled past 2.56 s) drops its newest samples; the rt thread counts them, and `TapeDropped` says how many.
    if out.has_room() {
        tape_buf.clear();
        let mut n = 0;
        while n < TAPE_BATCH_MAX {
            match ch.tape_rx.pop() {
                Ok(sample) => {
                    sample.encode_into(tape_buf);
                    n += 1;
                }
                Err(_) => break,
            }
        }
        if !tape_buf.is_empty() && !out.push(KIND_BIN_TAPE, tape_buf) {
            return false;
        }
    }
    true
}

pub(super) fn send_event(out: &mut ClientOut, ev: &IpcEvent) -> bool {
    match serde_json::to_vec(ev) {
        Ok(bytes) => out.push(KIND_JSON_EVENT, &bytes),
        Err(e) => {
            out.end(format!("an event could not be encoded: {e}"));
            false
        }
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::super::{AnchorCursor, Held, StopWaiters};
    use super::*;
    use crate::client_out::OUT_QUEUE_BYTES;
    use crate::ipc::tests::quiet_channels;
    use crate::rawlog::RawAnchor;

    /// One pass of `flush_to_client` and its write to the client: what reached it, as (event name, dropped) pairs for
    /// the two drop reports.
    fn flush_once(
        ch: &mut IpcChannels,
        drops: &mut Drops,
        out: &mut ClientOut,
    ) -> Vec<(String, u64)> {
        let mut tape_buf = Vec::new();
        let mut anchors = AnchorCursor::default();
        assert!(flush_to_client(
            ch,
            &mut tape_buf,
            &mut anchors,
            drops,
            out,
            &mut Held::default(),
            &mut StopWaiters::default(),
        ));
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let mut got = Vec::new();
        let mut bytes = wire.as_slice();
        let mut reader = FrameReader::new();
        while let Ok(Some((kind, payload))) = reader.try_read(&mut bytes) {
            if kind != KIND_JSON_EVENT {
                continue;
            }
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            if let Some(name) = ev["event"].as_str().filter(|n| n.ends_with("_dropped")) {
                got.push((name.to_string(), ev["dropped"].as_u64().unwrap()));
            }
        }
        got
    }

    /// Fills the client's queue until it has no room.
    fn fill(out: &mut ClientOut) {
        let filler = format!(r#"{{"event":"filler","pad":"{}"}}"#, " ".repeat(4096));
        let filler = filler.as_bytes();
        while out.has_room() {
            assert!(out.push(KIND_JSON_EVENT, filler));
        }
    }

    #[test]
    fn a_rising_count_of_refused_events_is_told_to_the_client_as_a_running_total_since_it_connected()
     {
        let mut ch = quiet_channels();
        ch.events_refused.store(5, Ordering::Relaxed);
        let mut drops = Drops::new(&ch);
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        assert_eq!(
            flush_once(&mut ch, &mut drops, &mut out),
            vec![],
            "nothing was refused since this client connected: the 5 before it are not its gap"
        );
        ch.events_refused.store(8, Ordering::Relaxed);
        ch.tape_dropped.store(40, Ordering::Relaxed);
        assert_eq!(
            flush_once(&mut ch, &mut drops, &mut out),
            vec![
                ("tape_dropped".to_string(), 40),
                ("events_dropped".to_string(), 3)
            ],
            "both counts are told, each with its own total"
        );
    }

    #[test]
    fn a_snapshot_a_newer_one_replaces_before_it_is_sent_is_counted_and_told() {
        let mut ch = quiet_channels();
        let (mut tx, rx) = rtrb::RingBuffer::new(4);
        ch.telem_rx = rx;
        let mut drops = Drops::new(&ch);
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        tx.push(TelemetrySnapshot::zero()).unwrap();
        assert_eq!(
            flush_once(&mut ch, &mut drops, &mut out),
            vec![],
            "one snapshot a pass is sent, nothing is lost"
        );
        for ticks in [32, 48, 64] {
            tx.push(TelemetrySnapshot {
                ticks,
                ..TelemetrySnapshot::zero()
            })
            .unwrap();
        }
        assert_eq!(
            flush_once(&mut ch, &mut drops, &mut out),
            vec![("telemetry_dropped".to_string(), 2)],
            "a pass three periods late sends the newest and says that two are missing"
        );
    }

    fn health_msg() -> sp2_core::wire::HealthMsg {
        sp2_core::wire::HealthMsg {
            seq: 7,
            f5_deferred: 0,
            f5_clipped: 0,
            stray: 0,
            bad_crc: 0,
            tx_refused: 0,
            tec: [0; sp2_core::wire::BUSES],
            rec: [0; sp2_core::wire::BUSES],
            asks: [0; sp2_core::LEGS],
            misses: [0; sp2_core::LEGS],
            skips: [0; sp2_core::LEGS],
            slips: [0; sp2_core::LEGS],
            giveups: [0; sp2_core::LEGS],
            reset: None,
            up_ms: None,
            turns: None,
            turns_crc: None,
            aux: None,
            fan: None,
            mpwr: None,
            ambiguous: None,
            down: None,
            quiet: None,
            tgt: None,
        }
    }

    /// Each HEALTH frame sent carries the daemon's drop counts as of sending (#1675): stamped by `flush_to_client`, not the
    /// zeros `HealthEvent::of` left in them.
    #[test]
    fn a_health_frame_sent_carries_the_daemons_drop_counts() {
        let mut ch = quiet_channels();
        ch.telem_dropped.store(3, Ordering::Relaxed);
        ch.tube_overflow.store(5, Ordering::Relaxed);
        ch.health_rx.push(HealthEvent::of(&health_msg(), 2.0, 1.0));
        let mut drops = Drops::new(&ch);
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let mut tape_buf = Vec::new();
        let mut anchors = AnchorCursor::default();
        assert!(flush_to_client(
            &mut ch,
            &mut tape_buf,
            &mut anchors,
            &mut drops,
            &mut out,
            &mut Held::default(),
            &mut StopWaiters::default(),
        ));
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let mut bytes = wire.as_slice();
        let mut reader = FrameReader::new();
        let mut health = None;
        while let Ok(Some((kind, payload))) = reader.try_read(&mut bytes) {
            if kind == KIND_JSON_EVENT {
                let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
                if ev["event"] == "health" {
                    health = Some(ev);
                }
            }
        }
        let health = health.expect("the health frame was sent");
        assert_eq!(
            health["telem_dropped"], 3,
            "the telemetry refusals ride the frame"
        );
        assert_eq!(
            health["tube_overflow"], 5,
            "the tube overflow rides the frame"
        );
    }

    #[test]
    fn a_count_that_rises_while_the_queue_has_no_room_is_told_when_room_returns() {
        let mut ch = quiet_channels();
        let mut drops = Drops::new(&ch);
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        fill(&mut out);
        ch.events_refused.store(2, Ordering::Relaxed);
        let first = flush_once(&mut ch, &mut drops, &mut out);
        assert!(
            first.iter().all(|(name, _)| name != "events_dropped"),
            "no room: the report waits, it does not end the session or disappear ({first:?})"
        );
        ch.events_refused.store(6, Ordering::Relaxed);
        let mut told = None;
        for _ in 0..3 {
            let got = flush_once(&mut ch, &mut drops, &mut out);
            if let Some((_, n)) = got.into_iter().find(|(name, _)| name == "events_dropped") {
                told = Some(n);
            }
        }
        assert_eq!(
            told,
            Some(6),
            "once the queue drained, the client is told the whole running total, the rises it waited through included"
        );
    }

    #[test]
    fn a_report_is_at_most_once_a_second_and_the_next_one_carries_every_rise_in_between() {
        let t0 = Instant::now();
        let second = Duration::from_secs(1);
        let mut report = DropReport::new(10);
        assert_eq!(report.due(10, t0), None, "no rise since connect");
        assert_eq!(report.due(13, t0), Some(3));
        assert_eq!(
            report.due(17, t0 + second / 2),
            None,
            "a second has not passed since the last report"
        );
        assert_eq!(
            report.due(17, t0 + second),
            Some(7),
            "the next report carries the rises it held back: 10 -> 17 is 7"
        );
        assert_eq!(
            report.due(17, t0 + second * 5),
            None,
            "the same total is never told twice"
        );
        assert_eq!(report.due(18, t0 + second * 6), Some(8));
    }

    #[test]
    fn an_anchor_whose_link_clock_was_unreadable_is_sent_with_null_time_and_scale() {
        let a = RawAnchor {
            segment: 3,
            t: f64::NAN,
            wall: 1.7e9,
            mono: 12.5,
            scale: f64::NAN,
        };
        let ev: serde_json::Value = serde_json::to_value(anchor_event(&a)).unwrap();
        assert_eq!(ev["event"], "raw_segment");
        assert_eq!(ev["segment"], 3);
        assert!(ev["t"].is_null() && ev["scale"].is_null(), "{ev}");
        assert_eq!(ev["wall"].as_f64(), Some(1.7e9));
    }
}
