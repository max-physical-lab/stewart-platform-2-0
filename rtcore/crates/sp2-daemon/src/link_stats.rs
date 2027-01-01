//! The link's counters (#1325): what the Python link counts in `LinkCore.stats` (host/link/linkcore.py), counted by the serial thread and
//! read by the RT thread into each telemetry frame, so the frame's `host.link` carries the same counts on both runners.
//!
//! One writer (the serial thread) and one reader (the RT thread's telemetry): each count is a relaxed atomic. A frame may read counts of
//! two neighbouring passes, never a torn value. `max_gap` is kept in nanoseconds so it fits an atomic integer.

use std::sync::atomic::{AtomicU64, Ordering};

/// The counters, as the serial thread updates them.
#[derive(Debug, Default)]
pub struct LinkStats {
    sent: AtomicU64,
    dropped: AtomicU64,
    status: AtomicU64,
    missed: AtomicU64,
    bad: AtomicU64,
    losses: AtomicU64,
    reconnects: AtomicU64,
    enables_acked: AtomicU64,
    max_gap_ns: AtomicU64,
}

/// The counters at one read, as the telemetry carries them.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct LinkCounts {
    /// TARGETs written to the board.
    pub sent: u64,
    /// TARGETs the RT thread made that were never written: a newer one replaced it in the same pass, the board held after a host silence,
    /// or the link went down with it queued. The Python link's `dropped` is its tick's TARGET not written, the same meaning.
    pub dropped: u64,
    /// STATUS frames received (decoded), the handshake's included.
    pub status: u64,
    /// STATUS frames the board sent that never arrived: gaps in its seq while connected, after the handshake (a jump of 1000 or more is not
    /// counted, as in Python).
    pub missed: u64,
    /// Frames the decoder rejected, over every connection.
    pub bad: u64,
    /// Connections that ended (not at shutdown).
    pub losses: u64,
    /// Connections made after the first.
    pub reconnects: u64,
    /// Enables the board processed: a STATUS whose `ack` reached the Enable's seq (the Python link's `enables_acked`, #984).
    pub enables_acked: u64,
    /// The longest time between two STATUS frames while connected, from the end of the handshake (s, link time).
    pub max_gap_s: f64,
}

impl LinkStats {
    pub fn sent(&self) {
        self.sent.fetch_add(1, Ordering::Relaxed);
    }

    pub fn dropped(&self, n: u64) {
        self.dropped.fetch_add(n, Ordering::Relaxed);
    }

    pub fn enable_acked(&self) {
        self.enables_acked.fetch_add(1, Ordering::Relaxed);
    }

    pub fn bad(&self, n: u64) {
        self.bad.fetch_add(n, Ordering::Relaxed);
    }

    pub fn lost(&self) {
        self.losses.fetch_add(1, Ordering::Relaxed);
    }

    pub fn reconnected(&self) {
        self.reconnects.fetch_add(1, Ordering::Relaxed);
    }

    /// `n` more STATUS frames decoded (the decoder's `statuses`, the handshake's included: every STATUS the board's link delivered).
    pub fn statuses(&self, n: u64) {
        self.status.fetch_add(n, Ordering::Relaxed);
    }

    /// A STATUS the connected loop took arrived `gap_s` after the one before it (or after the loop began), and `missed` of the board's seqs were
    /// skipped since that one.
    pub fn status_gap(&self, gap_s: f64, missed: u64) {
        self.missed.fetch_add(missed, Ordering::Relaxed);
        if gap_s.is_finite() && gap_s > 0.0 {
            self.max_gap_ns
                .fetch_max((gap_s * 1e9) as u64, Ordering::Relaxed);
        }
    }

    pub fn counts(&self) -> LinkCounts {
        let n = |a: &AtomicU64| a.load(Ordering::Relaxed);
        LinkCounts {
            sent: n(&self.sent),
            dropped: n(&self.dropped),
            status: n(&self.status),
            missed: n(&self.missed),
            bad: n(&self.bad),
            losses: n(&self.losses),
            reconnects: n(&self.reconnects),
            enables_acked: n(&self.enables_acked),
            max_gap_s: n(&self.max_gap_ns) as f64 * 1e-9,
        }
    }
}

/// The STATUS seqs skipped between `prev` and `seq` (16-bit, wrapping): 0 for the first STATUS of a connection, and for a jump of 1000 or more
/// (a board that restarted its count), as the Python link counts them (host/link/linkcore.py `on_frame`).
pub fn missed_between(prev: Option<u16>, seq: u16) -> u64 {
    match prev {
        Some(p) => {
            let miss = seq.wrapping_sub(p).wrapping_sub(1);
            if miss < 1000 { u64::from(miss) } else { 0 }
        }
        None => 0,
    }
}

/// Whether a STATUS with `ack` shows the board processed the command with seq `sent` (16-bit, wrapping: `ack` at or past `sent`).
pub fn acked(ack: u16, sent: u16) -> bool {
    ack.wrapping_sub(sent) < 0x8000
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn a_seq_gap_counts_the_frames_between_and_a_restart_counts_none() {
        assert_eq!(missed_between(None, 7), 0);
        assert_eq!(missed_between(Some(7), 8), 0);
        assert_eq!(missed_between(Some(7), 10), 2);
        assert_eq!(missed_between(Some(0xFFFF), 1), 1);
        assert_eq!(missed_between(Some(10), 5000), 0);
        assert_eq!(missed_between(Some(10), 10), 0);
    }

    #[test]
    fn an_ack_at_or_past_the_seq_acknowledges_it_across_the_wrap() {
        assert!(acked(5, 5) && acked(6, 5) && acked(2, 0xFFFE));
        assert!(!acked(4, 5) && !acked(0xFFFE, 2));
    }

    #[test]
    fn the_counts_read_back_what_was_counted_and_the_gap_keeps_its_largest() {
        let s = LinkStats::default();
        s.sent();
        s.sent();
        s.dropped(3);
        s.statuses(4);
        s.status_gap(0.010, 0);
        s.status_gap(0.250, 2);
        s.status_gap(0.020, 1);
        s.status_gap(f64::NAN, 0);
        s.bad(4);
        s.lost();
        s.reconnected();
        s.enable_acked();
        let c = s.counts();
        assert_eq!(
            (
                c.sent,
                c.dropped,
                c.status,
                c.missed,
                c.bad,
                c.losses,
                c.reconnects,
                c.enables_acked
            ),
            (2, 3, 4, 3, 4, 1, 1, 1)
        );
        assert!((c.max_gap_s - 0.250).abs() < 1e-9, "{}", c.max_gap_s);
    }
}
