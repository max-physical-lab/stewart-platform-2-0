use std::sync::atomic::Ordering;

use super::RawStats;

/// Watches the log for silence: no bytes appended for more than `limit_s` while the link is up. With the link up the
/// board streams, so a silent log then means nothing is being written to it (no call site, or a writer that stopped).
#[derive(Debug)]
pub struct QuietWatch {
    limit_s: f64,
    last_bytes: u64,
    /// When the log last grew, or the link came up, while the link is up. None while it is down.
    since: Option<f64>,
    /// A silence has been reported and not yet cleared.
    quiet: bool,
}

/// A transition [`QuietWatch`] reports.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum QuietEvent {
    /// The log has been silent with the link up for `for_s` seconds.
    Silent { for_s: f64 },
    /// The silence ended: bytes were appended, or the link went down.
    Cleared,
}

impl QuietWatch {
    pub fn new(limit_s: f64) -> Self {
        Self {
            limit_s,
            last_bytes: 0,
            since: None,
            quiet: false,
        }
    }

    /// One observation: whether the link is up, the log's appended byte count, and the monotonic time `now` in seconds.
    /// Reports each transition once.
    pub fn observe(&mut self, link_up: bool, bytes: u64, now: f64) -> Option<QuietEvent> {
        let grew = bytes > self.last_bytes;
        self.last_bytes = bytes;
        if !link_up || grew {
            self.since = link_up.then_some(now);
            return std::mem::take(&mut self.quiet).then_some(QuietEvent::Cleared);
        }
        let since = *self.since.get_or_insert(now);
        let for_s = now - since;
        if !self.quiet && for_s > self.limit_s {
            self.quiet = true;
            return Some(QuietEvent::Silent { for_s });
        }
        None
    }
}

/// Seconds between two reports of a growing drop count: a log that drops a record per tick must not send an event per tick.
pub const DROP_REPORT_S: f64 = 1.0;

/// What [`HealthWatch`] reports of the log's counters.
#[derive(Debug, Clone, PartialEq)]
pub enum RawHealth {
    /// Records not written (the ring was full, or the log had stopped): the running total.
    Dropped { dropped: u64 },
    /// The log stopped writing, once, with the first error that stopped it.
    Failed {
        errors: u64,
        dropped: u64,
        reason: String,
    },
}

/// Watches the log's counters so a record that is lost and a log that stopped are never silent (rule 13, #1445). It reports
/// the failure once and a growing drop count at most every [`DROP_REPORT_S`]. A report counts as made only once the caller
/// says it was sent ([`HealthWatch::sent`]): an event ring that is full leaves it to be offered again.
#[derive(Debug, Default)]
pub struct HealthWatch {
    reported_dropped: u64,
    last_report_s: Option<f64>,
    failed_reported: bool,
}

impl HealthWatch {
    /// What to report now, at monotonic time `now` seconds, or None.
    pub fn observe(&self, stats: &RawStats, now: f64) -> Option<RawHealth> {
        let dropped = stats.dropped.load(Ordering::Relaxed);
        if stats.failed.load(Ordering::Acquire) && !self.failed_reported {
            return Some(RawHealth::Failed {
                errors: stats.errors.load(Ordering::Relaxed),
                dropped,
                reason: stats.failure().unwrap_or_else(|| {
                    "the log stopped for a reason it did not record".to_string()
                }),
            });
        }
        let due = self.last_report_s.is_none_or(|t| now - t >= DROP_REPORT_S);
        (dropped > self.reported_dropped && due).then_some(RawHealth::Dropped { dropped })
    }

    /// The event `ev`, offered at `now`, was sent.
    pub fn sent(&mut self, ev: &RawHealth, now: f64) {
        self.last_report_s = Some(now);
        match ev {
            RawHealth::Dropped { dropped } => self.reported_dropped = *dropped,
            RawHealth::Failed { dropped, .. } => {
                self.failed_reported = true;
                self.reported_dropped = *dropped;
            }
        }
    }
}

#[cfg(all(test, machine = "stewart"))]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use std::io;
    use std::sync::atomic::Ordering;

    use super::*;
    use crate::rawlog::QUIET_LIMIT_S;

    #[test]
    fn quiet_watch_reports_a_silence_once_and_its_clearing() {
        let mut w = QuietWatch::new(QUIET_LIMIT_S);
        assert_eq!(w.observe(true, 0, 0.0), None);
        assert_eq!(w.observe(true, 0, 59.0), None);
        assert_eq!(
            w.observe(true, 0, 60.5),
            Some(QuietEvent::Silent { for_s: 60.5 })
        );
        assert_eq!(w.observe(true, 0, 61.0), None);
        assert_eq!(w.observe(true, 10, 62.0), Some(QuietEvent::Cleared));
        assert_eq!(
            w.observe(true, 10, 200.0),
            Some(QuietEvent::Silent { for_s: 138.0 })
        );
        assert_eq!(w.observe(false, 10, 201.0), Some(QuietEvent::Cleared));
        assert_eq!(w.observe(true, 10, 202.0), None);
        assert_eq!(
            w.observe(true, 10, 262.5),
            Some(QuietEvent::Silent { for_s: 60.5 })
        );
    }

    fn stats_with(dropped: u64) -> RawStats {
        let stats = RawStats::default();
        stats.dropped.store(dropped, Ordering::Relaxed);
        stats
    }

    #[test]
    fn health_watch_reports_a_growing_drop_count_at_most_once_a_second() {
        let stats = stats_with(0);
        let mut watch = HealthWatch::default();
        assert_eq!(
            watch.observe(&stats, 0.0),
            None,
            "nothing dropped, nothing to report"
        );
        stats.dropped.store(3, Ordering::Relaxed);
        let first = watch
            .observe(&stats, 10.0)
            .expect("the first drop is reported at once");
        assert_eq!(first, RawHealth::Dropped { dropped: 3 });
        watch.sent(&first, 10.0);
        assert_eq!(watch.observe(&stats, 10.5), None, "no growth, nothing new");
        stats.dropped.store(9, Ordering::Relaxed);
        assert_eq!(
            watch.observe(&stats, 10.5),
            None,
            "growth inside the period waits"
        );
        assert_eq!(
            watch.observe(&stats, 11.0),
            Some(RawHealth::Dropped { dropped: 9 }),
            "and goes out with the running total once the period is up"
        );
    }

    #[test]
    fn health_watch_offers_a_report_again_until_it_was_sent() {
        let stats = stats_with(2);
        let mut watch = HealthWatch::default();
        let ev = watch.observe(&stats, 1.0).unwrap();
        // The event ring was full: not sent, so the next look offers it again, unchanged.
        assert_eq!(watch.observe(&stats, 1.0), Some(ev.clone()));
        watch.sent(&ev, 1.1);
        assert_eq!(watch.observe(&stats, 5.0), None);
    }

    #[test]
    fn health_watch_reports_a_failed_log_once_with_its_reason() {
        let stats = stats_with(5);
        stats.record_failure(&io::Error::other("disk gone"));
        stats.record_failure(&io::Error::other("a later error"));
        stats.errors.store(2, Ordering::Relaxed);
        stats.failed.store(true, Ordering::Release);
        let mut watch = HealthWatch::default();
        let ev = watch.observe(&stats, 1.0).unwrap();
        assert_eq!(
            ev,
            RawHealth::Failed {
                errors: 2,
                dropped: 5,
                reason: "disk gone".to_string()
            },
            "the first error is the reason"
        );
        watch.sent(&ev, 1.0);
        assert_eq!(
            watch.observe(&stats, 1.5),
            None,
            "the failure is reported once"
        );
        stats.dropped.store(8, Ordering::Relaxed);
        assert_eq!(
            watch.observe(&stats, 2.0),
            Some(RawHealth::Dropped { dropped: 8 }),
            "what it drops after that is still counted"
        );
    }
}
