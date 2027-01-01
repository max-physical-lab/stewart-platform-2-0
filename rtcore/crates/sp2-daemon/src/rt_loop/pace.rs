//! When the tick loop (`super`) wakes: the grid, how late a tick was, and the sleep to the next one; and the lateness it reports.

use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

use sp2_core::tag_grid::LATE_REBASE_FRACTION;

use crate::link_clock::LinkTime;

const JITTER_RING: usize = 512;

pub(super) struct JitterStats {
    ring: [f32; JITTER_RING],
    scratch: [f32; JITTER_RING],
    count: usize,
    pub(super) overruns: u64,
}

impl JitterStats {
    pub(super) fn new() -> Self {
        Self {
            ring: [0.0; JITTER_RING],
            scratch: [0.0; JITTER_RING],
            count: 0,
            overruns: 0,
        }
    }

    pub(super) fn record(&mut self, late_ms: f32, overrun: bool) {
        self.ring[self.count % JITTER_RING] = late_ms;
        self.count += 1;
        if overrun {
            self.overruns += 1;
        }
    }

    pub(super) fn summary(&mut self) -> (f32, f32, f32) {
        let n = self.count.min(JITTER_RING);
        if n == 0 {
            return (0.0, 0.0, 0.0);
        }
        self.scratch[..n].copy_from_slice(&self.ring[..n]);
        self.scratch[..n].sort_unstable_by(f32::total_cmp);
        let p50 = self.scratch[n / 2];
        let p99 = self.scratch[(n * 99) / 100];
        let max = self.scratch[n - 1];
        (p50, p99, max)
    }
}

/// The times of one tick, from the link time the loop woke at (`link_s`) and the link time it was due.
pub(super) struct TickTimes {
    /// The time the tick's pose is computed at, stamped on the TARGET: the link time on the tag's whole-us grid.
    pub(super) now: f64,
    /// How late the tick woke (never negative).
    pub(super) late_s: f64,
    /// Whether the loop missed a whole period: the overrun the telemetry counts.
    pub(super) behind: bool,
    /// When the next tick is due: the old grid's, or `wall + period` once the tick was `period / 2` late (so no two tags are closer than
    /// half a period: a few us apart, the board reads the f32 rounding of q as acceleration, max-physical-lab/stewart-platform-2-0#1463).
    pub(super) next_t: f64,
}

/// Whether the loop's clock resumed between two ticks, `(time, read from the file)` each: the time is not after the last tick's (the file
/// read again behind a time carried through a read error), or it is the file's after a time that was carried (the daemon's wall clock before
/// the first good read, which the file's link time can be far ahead of or behind: max-physical-lab/stewart-platform-2-0#1485). The
/// time moved by the clock, not by the loop: the tick has no lateness (no overrun, no jitter), and the next is due a period on from it.
pub(super) fn clock_resumed(last: (f64, bool), now: (f64, bool)) -> bool {
    now.0 <= last.0 || now.0.is_nan() || (now.1 && !last.1)
}

pub(super) fn tick_times(link_s: f64, next_t: f64, period_s: f64, resumed: bool) -> TickTimes {
    let now = sp2_core::wire::tag_time(link_s);
    if resumed {
        return TickTimes {
            now,
            late_s: 0.0,
            behind: false,
            next_t: link_s + period_s,
        };
    }
    let late_s = (link_s - next_t).max(0.0);
    let behind = late_s >= period_s;
    TickTimes {
        now,
        late_s,
        behind,
        next_t: if late_s >= period_s * LATE_REBASE_FRACTION {
            link_s + period_s
        } else {
            next_t + period_s
        },
    }
}

/// Sleep until link time `target_s`: wall sleeps of what is left over the scale the link clock runs at, in slices, and re-read each time (a
/// link time the emulator holds keeps the loop waiting, as the Python runner's clock does).
pub(super) fn sleep_until(link: &mut LinkTime, target_s: f64, shutdown: &AtomicBool) {
    loop {
        if shutdown.load(Ordering::Relaxed) {
            return;
        }
        let rem = target_s - link.tick_s();
        if rem <= 0.0 {
            return;
        }
        let slice = (rem / link.scale_hint()).min(0.05);
        thread::sleep(Duration::from_secs_f64(slice));
    }
}
