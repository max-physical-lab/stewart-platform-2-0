//! The link reader's silences, watched from outside the reader (#1272).
//!
//! The reader measures the gap before a pass when the pass comes, so a silence with no pass after it reports nothing: a reader stuck in a
//! call, or out of its loop with its link, never passes again. The reader therefore records every pass, and its loop's exit, in its
//! history (`reader_history`), which this watch drains every PERIOD on a thread of its own, so every gap is measured exactly, however late
//! the watch looks. The rules are host/base/stallwatch.py's `StallWatch._threads`, with the link reader's own cut for the hold: a silence
//! of HOLD_S (LINK_STALL_S, 40 ms; StallWatch holds a thread at THREAD_STALL_S, 100 ms) still going at a look once it is that old is held
//! there, at the phase the reader is in at that look, which asks the host for the machine's picture (`ThreadHold`, once per silence). One
//! still going at OPEN_S is reported `open`. A silence ends at the reader's next pass or at its exit, and is reported with its counters
//! and the phase it was held in. A silence the watch never held (it ended before the first look past its cut, or began and ended between
//! two looks) is reported with no phase: where the reader was in it is not known, and it asks no picture.
//!
//! The looks are PERIOD apart, so a silence that ends within one PERIOD after its cut ends before the look that would hold it. A silence's
//! counters run from the look before its first pass: normally at most one PERIOD before the silence, but after a blind watch (`blind_ms`,
//! how long it had not looked before its report) that much earlier, and the silences that begin in one batch of history share that base.
//! A pass is stamped just before its push, so a reader preempted between the two is seen late. Unlike StallWatch there is no grace after
//! the daemon itself was paused: that silence is the reader's, and is reported once the daemon runs again. Connecting is not watched: the
//! reader records no pass until a connection's loop starts, and `link_state` reports the link down until then. At shutdown the watch stops
//! at its next look, so a silence still under way then may go unreported.

use std::io;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use crate::event_tx::EventTx;
use crate::link_clock::LinkTime;

use crate::os_rt::{elapsed_s, promote_as_hub};
use crate::process_usage::{Counters, Meter, Usage};
use crate::protocol::IpcEvent;
use crate::reader_history::{Event, Phase, Stream};
use crate::serial_io::LINK_STALL_S;

mod report;
pub use report::Report;

/// The silence the host's picture is asked for at, and the least one reported.
pub const HOLD_S: f64 = LINK_STALL_S;
/// A silence still going at this many seconds is reported `open` (host/base/stallwatch.py `OPEN_S`).
pub const OPEN_S: f64 = 1.0;
/// Seconds between two looks of the watch.
const PERIOD: Duration = Duration::from_millis(5);

/// Seconds late that is a run gap of the daemon (`RunGap`): the Python hub's process stall (host/base/stallwatch.py STALL_S), over half of the
/// G474's 250 ms host-quiet budget less the worst loop gap.
pub const RUN_GAP_S: f64 = 0.04;

/// The daemon's own run gaps, seen from the watch's thread (log:process_stall, #1303): a look that comes RUN_GAP_S or more after the period
/// the thread slept is a span in which the OS did not run it. There is no interpreter lock here, so one thread late is not every thread
/// late; it is the thread that sees every other's silence, and for that long it saw none (the silences it then reports carry `blind_ms`).
/// The counters over the gap (`core_wait_ms`: waiting for a core) tell the machine's load from the daemon's own.
#[derive(Clone, Copy, Debug)]
struct RunGap {
    last: f64,
    usage: Usage,
}

impl RunGap {
    /// The look at `now` (wall s): `(ms late, counters over the gap)` where it is RUN_GAP_S or more late.
    fn look(&mut self, now: f64, usage: Usage) -> Option<(f64, Counters)> {
        let late = now - self.last - PERIOD.as_secs_f64();
        let then = self.usage;
        (self.last, self.usage) = (now, usage);
        (late >= RUN_GAP_S).then(|| (late * 1e3, usage.since(then)))
    }
}
/// A silence under way: the pass it began at, and the daemon's counters at the look before that pass, where its counters start.
#[derive(Clone, Copy, Debug)]
struct Silence {
    start: f64,
    base: Usage,
}

/// What one look sees besides the history: how long the watch had not looked, the counters now, and at the look before.
struct Look {
    blind_ms: f64,
    usage: Usage,
    prev: Usage,
}

/// The watch's state between looks. `look` is all of its logic, so the tests drive it without a thread or a clock.
#[derive(Default)]
pub struct Watch {
    /// The silence under way: from the reader's last pass, until its next pass or its exit (None).
    silence: Option<Silence>,
    /// The phase the reader was in when the watch held the silence under way (None: not held).
    held: Option<Phase>,
    /// The silence under way has been reported `open`.
    said_open: bool,
    /// When the watch last looked, and the counters then.
    looked: Option<(f64, Usage)>,
}

impl Watch {
    /// A watch that starts at `now` with the counters `usage`, before the reader's first pass: a silence that starts at that pass counts
    /// from these counters.
    pub fn started(now: f64, usage: Usage) -> Self {
        Self {
            looked: Some((now, usage)),
            ..Self::default()
        }
    }

    /// Drops the silence under way: after a hole in the history nothing is known of it.
    fn forget_silence(&mut self) {
        self.silence = None;
        self.held = None;
        self.said_open = false;
    }

    /// One look at `now`: the reader's history since the last look (`events`, oldest first), the phase the reader is in now, the daemon's
    /// counters, and whether the history lost events after its last one (`hole`). `now` is taken before the history is drained, and a pass
    /// is stamped before its push: a pass in `events` may lie before `now`, and the counters a silence starts from are the look before
    /// this one's. After a hole the silence under way may have ended in the lost events, so it is forgotten, not held.
    pub fn look(
        &mut self,
        now: f64,
        events: &[Event],
        phase: Phase,
        usage: Usage,
        hole: bool,
    ) -> Vec<Report> {
        let look = Look {
            blind_ms: self.looked.map_or(0.0, |(at, _)| (now - at) * 1e3),
            usage,
            prev: self.looked.map_or(usage, |(_, then)| then),
        };
        let mut out = Vec::new();
        for event in events {
            match *event {
                Event::Pass { at } => {
                    self.close(at, &look, &mut out);
                    self.silence = Some(Silence {
                        start: at,
                        base: look.prev,
                    });
                }
                Event::Exit { at } => self.close(at, &look, &mut out),
            }
        }
        if hole {
            self.forget_silence();
        } else if let Some(silence) = self.silence {
            self.hold_and_open(now, silence, phase, &look, &mut out);
        }
        self.looked = Some((now, usage));
        out
    }

    /// Holds the silence under way once it is HOLD_S old (at the phase the reader is in then, and the host's picture is asked for), and
    /// reports it `open` once it is OPEN_S old. Each happens once per silence.
    fn hold_and_open(
        &mut self,
        now: f64,
        silence: Silence,
        phase: Phase,
        look: &Look,
        out: &mut Vec<Report>,
    ) {
        if self.held.is_none() && now - silence.start >= HOLD_S {
            self.held = Some(phase);
            out.push(Report::Hold { phase });
        }
        let (Some(held), false) = (self.held, self.said_open) else {
            return;
        };
        if now - silence.start < OPEN_S {
            return;
        }
        out.push(Report::Stall {
            ms: (now - silence.start) * 1e3,
            open: true,
            blind_ms: look.blind_ms,
            counters: look.usage.since(silence.base),
            phase: Some(held),
        });
        self.said_open = true;
    }

    /// Closes the silence under way at `at`, if there is one. It is reported when the watch held it, or when it is HOLD_S or longer; a
    /// silence the watch never held is reported with no phase.
    fn close(&mut self, at: f64, look: &Look, out: &mut Vec<Report>) {
        let Some(silence) = self.silence.take() else {
            return;
        };
        let len = at - silence.start;
        let held = self.held.take();
        self.said_open = false;
        if held.is_none() && len < HOLD_S {
            return;
        }
        out.push(Report::Stall {
            ms: len * 1e3,
            open: false,
            blind_ms: look.blind_ms,
            counters: look.usage.since(silence.base),
            phase: held,
        });
    }
}

/// The watch's thread: looks every PERIOD until `shutdown`, and sends each report to the host as an IPC event. It watches two histories
/// alike: the link reader's passes (`stream`, `real-link`), and the TARGETs written with the board on (`target`, `target`: what the G474
/// holds on at FW_USB_QUIET, whichever thread is to blame, as host/base/stallwatch.py watched both, #945). The serial thread writes both, so
/// a TARGET silence is held at the phase the reader is in. Each is judged on its own clock (#1499): the reader's passes on the daemon's
/// wall clock (it passes every poll, whatever the board sends: its silence is the daemon's own), the TARGETs on link time (`link`), the
/// board's clock, which FW_USB_QUIET counts on and the loop that writes them is paced on (#1485): a link time the emulator holds is no
/// TARGET silence, as on host/base/stallwatch.py's link clock. Where the two are one (REAL, no clock file) nothing differs. A report's
/// `ms` and `blind_ms` are on its watch's clock: wall ms for `real-link`, link ms for `target` (a watch blind while link time is held
/// reads 0 there). `link` is this thread's own LinkTime, on the process's floor: where the file's line goes back, it holds the same
/// monotone time as every other reader of the file. Its first read, which may wait for the file's lock, is on the watch's thread, not
/// the caller's.
pub fn spawn(
    origin: Instant,
    mut link: LinkTime,
    mut stream: Stream,
    mut target: Stream,
    shutdown: Arc<AtomicBool>,
    mut events: EventTx<IpcEvent>,
) -> io::Result<JoinHandle<()>> {
    let meter = Meter::default();
    let mut watch = Watch::started(elapsed_s(origin), meter.read());
    thread::Builder::new()
        .name("link-watch".to_string())
        .spawn(move || {
            promote_as_hub("link-watch");
            let mut target_watch = Watch::started(link.tick_s(), meter.read());
            let mut gap = RunGap {
                last: elapsed_s(origin),
                usage: meter.read(),
            };
            let mut batch = Vec::new();
            while !shutdown.load(Ordering::Relaxed) {
                let (wall, link_now) = (elapsed_s(origin), link.tick_s());
                let usage = meter.read();
                if let Some((ms, c)) = gap.look(wall, usage) {
                    let _ = events.push(IpcEvent::ProcessStall {
                        ms,
                        majflt: c.majflt,
                        csw: c.csw,
                        core_wait_ms: c.core_wait_ms,
                    });
                }
                let phase = stream.phase();
                for (watch, history, thread, now) in [
                    (&mut watch, &mut stream, report::READER, wall),
                    (&mut target_watch, &mut target, report::TARGET, link_now),
                ] {
                    batch.clear();
                    history.drain_into(&mut batch);
                    // The events drained all lie before a hole, if there is one: it follows the last of them.
                    let hole = history.take_overflowed();
                    for report in watch.look(now, &batch, phase, usage, hole) {
                        let _ = events.push(report.event(thread));
                    }
                }
                thread::sleep(PERIOD);
            }
        })
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod tests {
    use super::*;

    /// A look on time is no run gap, nor is one RUN_GAP_S less a hair late; one RUN_GAP_S late is, measured from the period, with the
    /// counters over the gap; the next look runs from the late one.
    #[test]
    fn a_look_run_gap_s_after_its_period_is_a_run_gap_with_its_counters() {
        let p = PERIOD.as_secs_f64();
        let mut gap = RunGap {
            last: 0.0,
            usage: usage(1, 10, 0.5),
        };
        assert_eq!(gap.look(p, usage(1, 11, 0.5)), None);
        assert_eq!(
            gap.look(2.0 * p + RUN_GAP_S - 1e-6, usage(1, 12, 0.5)),
            None
        );
        let t = 3.0 * p + 2.0 * RUN_GAP_S;
        let (ms, c) = gap.look(t, usage(3, 20, 0.53)).expect("a run gap");
        assert!((ms - (RUN_GAP_S * 1e3 + 1e-3)).abs() < 1e-6, "{ms}");
        assert_eq!((c.majflt, c.csw), (2, 8));
        assert!(close(c.core_wait_ms.unwrap(), 30.0));
        assert_eq!(gap.look(t + p, usage(3, 21, 0.53)), None);
    }

    /// The watch's clock at `ms` milliseconds.
    fn at(ms: u32) -> f64 {
        f64::from(ms) / 1e3
    }

    fn usage(majflt: u64, csw: u64, core_wait_s: f64) -> Usage {
        Usage {
            majflt,
            csw,
            core_wait_s: Some(core_wait_s),
        }
    }

    fn pass(ms: u32) -> Event {
        Event::Pass { at: at(ms) }
    }

    fn exit(ms: u32) -> Event {
        Event::Exit { at: at(ms) }
    }

    fn close(a: f64, b: f64) -> bool {
        (a - b).abs() < 1e-6
    }

    /// One look at `ms` with the history `events` since the last one.
    fn look(w: &mut Watch, ms: u32, events: &[Event], phase: Phase, u: Usage) -> Vec<Report> {
        w.look(at(ms), events, phase, u, false)
    }

    /// One look at `ms` after a hole in the history, with the events before it.
    fn look_after_hole(
        w: &mut Watch,
        ms: u32,
        events: &[Event],
        phase: Phase,
        u: Usage,
    ) -> Vec<Report> {
        w.look(at(ms), events, phase, u, true)
    }

    /// Looks every 5 ms from `from` to `to` (both in ms), with no history in between.
    fn quiet(w: &mut Watch, from: u32, to: u32, phase: Phase, u: Usage) -> Vec<Report> {
        (from..=to)
            .step_by(5)
            .flat_map(|ms| look(w, ms, &[], phase, u))
            .collect()
    }

    fn holds(reports: &[Report]) -> usize {
        reports
            .iter()
            .filter(|r| matches!(r, Report::Hold { .. }))
            .count()
    }

    fn stalls(reports: &[Report]) -> Vec<Report> {
        reports
            .iter()
            .copied()
            .filter(|r| matches!(r, Report::Stall { .. }))
            .collect()
    }

    /// The ms, openness, phase and counters of a stall report.
    fn parts(report: Report) -> (f64, bool, Option<Phase>, Counters) {
        let Report::Stall {
            ms,
            open,
            phase,
            counters,
            ..
        } = report
        else {
            panic!("not a stall: {report:?}")
        };
        (ms, open, phase, counters)
    }

    #[test]
    fn silence_with_no_beat_after_it_is_still_reported_with_the_counters_and_asks_for_the_picture()
    {
        let mut w = Watch::default();
        // The reader passed at 1.000 s, in its poll, and went quiet: no pass comes after it.
        let mut out = look(&mut w, 1000, &[pass(1000)], Phase::Poll, usage(3, 10, 0.5));
        out.extend(quiet(&mut w, 1005, 1295, Phase::Poll, usage(3, 10, 0.5)));
        // Its loop returned at 1.300 s, by then in its read: the silence ends there, counted to there, in the phase it was held in.
        out.extend(look(
            &mut w,
            1300,
            &[exit(1300)],
            Phase::Read,
            usage(4, 25, 0.9),
        ));

        assert_eq!(holds(&out), 1, "the picture is asked once: {out:?}");
        assert!(
            out.contains(&Report::Hold { phase: Phase::Poll }),
            "{out:?}"
        );
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let Report::Stall {
            ms,
            open,
            blind_ms,
            counters,
            phase,
        } = found[0]
        else {
            panic!("{:?}", found[0])
        };
        assert!(!open, "300 ms is closed, not open");
        assert!(close(ms, 300.0), "{ms}");
        assert!(
            close(blind_ms, 5.0),
            "the look before the end was 5 ms earlier: {blind_ms}"
        );
        assert_eq!(counters.majflt, 1);
        assert_eq!(counters.csw, 15);
        assert!(
            counters.core_wait_ms.is_some_and(|c| close(c, 400.0)),
            "{counters:?}"
        );
        assert_eq!(phase, Some(Phase::Poll));
    }

    #[test]
    fn a_silence_that_does_not_end_is_reported_once_while_it_is_still_open() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        let mut out = look(&mut w, 1000, &[pass(1000)], Phase::Flush, u);
        out.extend(quiet(&mut w, 1005, 2495, Phase::Flush, u));
        // The reader passes again at 2.500 s, having been in its flush until then: the silence ends there.
        out.extend(look(&mut w, 2500, &[pass(2500)], Phase::Loop, u));

        assert_eq!(holds(&out), 1, "{out:?}");
        let found = stalls(&out);
        assert_eq!(
            found.len(),
            2,
            "one report while open, one at the end: {out:?}"
        );
        let (open_ms, open, _, _) = parts(found[0]);
        let (closed_ms, closed_open, closed_phase, _) = parts(found[1]);
        assert!(open && !closed_open, "{out:?}");
        assert!(close(open_ms, 1000.0), "{open_ms}");
        assert!(close(closed_ms, 1500.0), "{closed_ms}");
        assert_eq!(closed_phase, Some(Phase::Flush), "the phase it was held in");
    }

    #[test]
    fn a_silence_between_two_looks_is_reported_as_it_ends_with_the_time_the_watch_was_blind() {
        let mut w = Watch::default();
        assert!(look(&mut w, 1000, &[pass(1000)], Phase::Read, usage(1, 1, 0.0)).is_empty());
        // The watch next looks at 1.200 s; the reader's pass at 1.190 s came after a silence the watch never looked into.
        let out = look(&mut w, 1200, &[pass(1190)], Phase::Loop, usage(2, 9, 0.2));

        assert_eq!(
            holds(&out),
            0,
            "a silence the watch never held asks no picture: {out:?}"
        );
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let Report::Stall {
            ms,
            open,
            blind_ms,
            counters,
            phase,
        } = found[0]
        else {
            panic!("{:?}", found[0])
        };
        assert!(!open);
        assert!(close(ms, 190.0), "{ms}");
        assert!(close(blind_ms, 200.0), "{blind_ms}");
        assert_eq!(counters.majflt, 1);
        assert_eq!(counters.csw, 8);
        assert!(
            counters.core_wait_ms.is_some_and(|c| close(c, 200.0)),
            "{counters:?}"
        );
        assert_eq!(phase, None, "never held: where the reader was is not known");
    }

    #[test]
    fn a_pause_shorter_than_the_hold_is_neither_held_nor_reported() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        assert!(look(&mut w, 1000, &[pass(1000)], Phase::Loop, u).is_empty());
        // Quiet for 30 ms, then a pass that came 30 ms late.
        assert!(look(&mut w, 1030, &[], Phase::Poll, u).is_empty());
        assert!(look(&mut w, 1035, &[pass(1030)], Phase::Loop, u).is_empty());
    }

    #[test]
    fn an_unheld_pause_of_the_hold_length_is_reported_with_no_phase_and_asks_no_picture() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        assert!(look(&mut w, 1000, &[pass(1000)], Phase::Poll, u).is_empty());
        // The next look is at 1.050 s: the silence of 50 ms began and ended between the two looks.
        let out = look(&mut w, 1050, &[pass(1050)], Phase::Loop, u);
        assert_eq!(holds(&out), 0, "{out:?}");
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let (ms, open, phase, _) = parts(found[0]);
        assert!(!open && close(ms, 50.0), "{ms}");
        assert_eq!(phase, None);
    }

    #[test]
    fn the_reader_leaving_its_loop_ends_the_silence_counted_to_there_and_a_return_is_no_silence() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        let mut out = look(&mut w, 1000, &[pass(1000)], Phase::Poll, u);
        out.extend(quiet(&mut w, 1005, 1045, Phase::Poll, u));
        assert_eq!(holds(&out), 1, "{out:?}");

        let out = look(&mut w, 1500, &[exit(1500)], Phase::Poll, u);
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let (ms, open, phase, _) = parts(found[0]);
        assert!(!open);
        assert!(close(ms, 500.0), "{ms}");
        assert_eq!(phase, Some(Phase::Poll));

        // It comes back with a pass at 3.000 s: the link was down in between, which is no silence of the reader.
        let back = look(&mut w, 3000, &[pass(3000)], Phase::Loop, u);
        assert!(back.is_empty(), "{back:?}");
    }

    #[test]
    fn a_daemon_stopped_for_300_ms_reports_the_silence_once_it_runs_again() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        assert!(look(&mut w, 1000, &[pass(1000)], Phase::Poll, u).is_empty());
        // Stopped: no looks until 1.300 s, when the reader's pass comes with the watch's next look. The silence was never held, so it
        // asks no picture: it is reported exactly, once, when it ends.
        let out = look(&mut w, 1300, &[pass(1300)], Phase::Loop, u);
        assert_eq!(holds(&out), 0, "{out:?}");
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let (ms, open, _, _) = parts(found[0]);
        assert!(!open);
        assert!(close(ms, 300.0), "{ms}");
    }

    #[test]
    fn a_watch_blind_for_a_while_while_the_reader_keeps_passing_reports_no_silence() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        assert!(look(&mut w, 1000, &[pass(1000)], Phase::Loop, u).is_empty());
        // The watch is not scheduled for 100 ms; the reader passed every millisecond meanwhile.
        let events: Vec<Event> = (1001..=1100).map(pass).collect();
        let out = look(&mut w, 1100, &events, Phase::Loop, u);
        assert!(out.is_empty(), "{out:?}");
    }

    #[test]
    fn a_watch_that_looks_again_past_both_cuts_holds_and_opens_the_silence_at_once_with_its_counters()
     {
        let mut w = Watch::default();
        assert!(look(&mut w, 1000, &[pass(1000)], Phase::Poll, usage(0, 0, 0.0)).is_empty());
        // The watch was not scheduled for 1.1 s: its next look is past both cuts, and the counters grew through the silence.
        let out = look(&mut w, 2100, &[], Phase::Poll, usage(7, 3, 0.4));
        assert_eq!(holds(&out), 1, "{out:?}");
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let Report::Stall {
            ms,
            open,
            blind_ms,
            counters,
            phase,
        } = found[0]
        else {
            panic!("{:?}", found[0])
        };
        assert!(open);
        assert!(close(ms, 1100.0), "{ms}");
        assert!(close(blind_ms, 1100.0), "{blind_ms}");
        assert_eq!(counters.majflt, 7);
        assert_eq!(counters.csw, 3);
        assert!(
            counters.core_wait_ms.is_some_and(|c| close(c, 400.0)),
            "{counters:?}"
        );
        assert_eq!(phase, Some(Phase::Poll));
    }

    #[test]
    fn a_silence_is_counted_from_its_start_and_keeps_the_phase_it_was_held_in() {
        let mut w = Watch::default();
        let mut out = look(&mut w, 1000, &[pass(1000)], Phase::Poll, usage(0, 0, 0.0));
        // Faults grow by one per millisecond of the silence: the hold comes at 40 ms, and the counters must still cover all 45 ms.
        for ms in (1005..1045).step_by(5) {
            out.extend(look(
                &mut w,
                ms,
                &[],
                Phase::Poll,
                usage(u64::from(ms - 1000), 0, 0.0),
            ));
        }
        assert_eq!(holds(&out), 1, "{out:?}");
        // The loop returns at 1.045 s, by then in its read.
        out.extend(look(
            &mut w,
            1045,
            &[exit(1045)],
            Phase::Read,
            usage(45, 0, 0.0),
        ));
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let (ms, open, phase, counters) = parts(found[0]);
        assert!(!open && close(ms, 45.0), "{ms}");
        assert_eq!(
            counters.majflt, 45,
            "the faults of the whole silence, not of its last 5 ms: {counters:?}"
        );
        assert_eq!(
            phase,
            Some(Phase::Poll),
            "the phase it was held in, not the one it ended in"
        );
    }

    #[test]
    fn two_silences_in_a_row_are_each_held_opened_and_reported() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        let mut out = look(&mut w, 1000, &[pass(1000)], Phase::Poll, u);
        // The first silence: held at 40 ms, open at 1 s, ended by the pass at 2.100 s.
        out.extend(quiet(&mut w, 1005, 2095, Phase::Poll, u));
        out.extend(look(&mut w, 2100, &[pass(2100)], Phase::Poll, u));
        // The second, from 2.100 s: held and open the same way, ended by the pass at 3.200 s.
        out.extend(quiet(&mut w, 2105, 3195, Phase::Poll, u));
        out.extend(look(&mut w, 3200, &[pass(3200)], Phase::Poll, u));

        assert_eq!(holds(&out), 2, "{out:?}");
        let found = stalls(&out);
        let opens: Vec<bool> = found.iter().map(|r| parts(*r).1).collect();
        assert_eq!(
            opens,
            [true, false, true, false],
            "each silence opens once and closes once: {out:?}"
        );
        assert!(close(parts(found[1]).0, 1100.0), "{:?}", found[1]);
        assert!(close(parts(found[3]).0, 1100.0), "{:?}", found[3]);
    }

    #[test]
    fn after_a_hole_the_silence_under_way_is_forgotten_and_its_end_is_not_reported() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        let mut out = look(&mut w, 1000, &[pass(1000)], Phase::Poll, u);
        out.extend(quiet(&mut w, 1005, 1045, Phase::Poll, u));
        assert_eq!(holds(&out), 1, "{out:?}");
        // A hole after the last look: the silence under way may have ended in it, so it is forgotten, and its end is not reported.
        let hole = look_after_hole(&mut w, 1050, &[], Phase::Poll, u);
        assert!(hole.is_empty(), "{hole:?}");
        let after = look(&mut w, 1500, &[exit(1500)], Phase::Poll, u);
        assert!(after.is_empty(), "{after:?}");
    }

    #[test]
    fn a_hole_keeps_the_history_before_it_and_forgets_the_silence_under_way() {
        let mut w = Watch::default();
        let u = usage(0, 0, 0.0);
        let mut out = look(&mut w, 1000, &[pass(1000)], Phase::Poll, u);
        out.extend(quiet(&mut w, 1005, 1095, Phase::Poll, u));
        // The pass at 1.100 is the last event before the hole: it ends the silence, which is reported as held, and it starts one whose end
        // may lie in the hole, which is forgotten and so never held.
        out.extend(look_after_hole(&mut w, 1100, &[pass(1100)], Phase::Loop, u));
        out.extend(look(&mut w, 1105, &[], Phase::Loop, u));
        assert_eq!(holds(&out), 1, "{out:?}");
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let (ms, open, phase, _) = parts(found[0]);
        assert!(!open && close(ms, 100.0), "{ms}");
        assert_eq!(phase, Some(Phase::Poll), "held at 40 ms, in its poll");
    }

    #[test]
    fn a_watch_started_before_the_reader_counts_a_silence_from_the_counters_it_started_with() {
        let mut w = Watch::started(0.9, usage(0, 0, 0.0));
        // The reader's first pass comes at 1.000 s, when the watch's first look does.
        assert!(look(&mut w, 1000, &[pass(1000)], Phase::Loop, usage(2, 1, 0.0)).is_empty());
        let out = look(&mut w, 1300, &[exit(1300)], Phase::Read, usage(4, 3, 0.0));
        let found = stalls(&out);
        assert_eq!(found.len(), 1, "{out:?}");
        let (_, _, _, counters) = parts(found[0]);
        assert_eq!(
            counters.majflt, 4,
            "from the start, not from the look at 1.000 s: {counters:?}"
        );
    }
}
