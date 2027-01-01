//! `LinkTime`: the one clock a daemon thread tells link time by, over the host's file (`LinkClock`) or, with no file, the wall. It keeps
//! the thread's time through a file that cannot be read.

use std::time::Instant;

use super::LinkClock;
use crate::diag::warn;
use crate::os_rt::elapsed_s;

/// The daemon's plant clock: link time read from the host's file when the host gave one (SIM, where the emulator's world holds
/// it), or the daemon's own wall clock when it did not (REAL: no emulator publishes, so the segment is the wall).
pub struct LinkTime {
    origin: Instant,
    clock: Option<LinkClock>,
    failing: bool,
    /// The last link time read, with the wall second it was read at: what `tick_s` extends while the file cannot be read.
    last_good: Option<(f64, f64)>,
}

impl LinkTime {
    pub fn new(origin: Instant, clock: Option<LinkClock>) -> Self {
        Self {
            origin,
            clock,
            failing: false,
            last_good: None,
        }
    }

    /// Wall seconds since the daemon's origin: the RT loop's pacing clock, which the link clock does not move.
    pub fn wall_s(&self) -> f64 {
        elapsed_s(self.origin)
    }

    /// The time the RT loop paces and tags its ticks on: link time, the clock the plant's STATUS times and the board's clock fit (`up`) are
    /// on. Where the file cannot be read, the last link time read, carried on at the scale last seen (1 before any): the loop must keep
    /// time, while the statuses it judges on this clock are stale (max-physical-lab/stewart-platform-2-0#1485).
    pub fn tick_s(&mut self) -> f64 {
        self.tick_pair().0
    }

    /// `tick_s`, and the link time as `now` gives it: the same number when the file was read, NaN when it was not (what a status is judged on).
    pub fn tick_pair(&mut self) -> (f64, f64) {
        let wall = self.wall_s();
        let t = self.now();
        if t.is_finite() {
            self.last_good = Some((t, wall));
            return (t, t);
        }
        let carried = match self.last_good {
            Some((link, at)) => link + (wall - at) * self.scale_hint(),
            None => wall,
        };
        (carried, t)
    }

    /// The time a STATUS silence is judged on (#1531): the board's own time, as the Python link judges it (host/link/linksup.py
    /// `link.clock.now()`). With no clock file (REAL) it is the wall, the same seconds as before (`elapsed_s(origin)`). On the emulator it is
    /// link time, which the emulator's world holds while that world is stopped, so a short stop is latency, not a silence; a world stopped
    /// for `EMU_HANG` (or behind for `HOLD_MAX`) releases the hold (sp2-core `cap_of`), link time runs on and the silence trips. Where the
    /// file cannot be read it is the time carried on at the last scale: finite, so a silence is still judged (a NaN would never trip).
    pub fn status_s(&mut self) -> f64 {
        self.tick_s()
    }

    /// Link seconds per wall second, as last seen; 1 on the wall clock and before the file was read.
    pub fn scale_hint(&self) -> f64 {
        match self.clock.as_ref().and_then(|c| c.last_scale()) {
            Some(scale) if scale.is_finite() && scale > 0.0 => scale,
            _ => 1.0,
        }
    }

    /// Link time now, and the scale it runs at (link seconds per monotonic second): what a raw segment's anchor pairs with the
    /// wall clock. The scale is 1 on the wall clock, and NaN where the clock file has not been read yet.
    pub fn now_and_scale(&mut self) -> (f64, f64) {
        let t = self.now();
        let scale = match self.clock.as_ref() {
            None => 1.0,
            Some(clock) => clock.last_scale().unwrap_or(f64::NAN),
        };
        (t, scale)
    }

    /// Plant time now, in link seconds. NaN while the file cannot be read: a status judged at NaN is stale, so a drive or enable
    /// is refused rather than trusted. The failure is logged when it starts, not on every read.
    pub fn now(&mut self) -> f64 {
        let Some(clock) = self.clock.as_mut() else {
            return elapsed_s(self.origin);
        };
        match clock.now() {
            Ok(t) => {
                self.failing = false;
                t
            }
            Err(e) => {
                if !self.failing {
                    warn(&format!(
                        "sp2-daemon: link clock unreadable; statuses are stale until it is: {e}"
                    ));
                    self.failing = true;
                }
                f64::NAN
            }
        }
    }
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use std::fs::File;
    use std::io;
    use std::os::fd::AsRawFd;
    use std::thread;
    use std::time::Duration;

    use super::super::tests::{temp_path, write_file};
    use super::super::{Floor, file_bytes, lock, monotonic_s, unlock};
    use super::*;

    /// A clock file whose link time runs at `scale`, 2 wall s along: link time 10 + 2 scale now.
    fn running_at(name: &str, scale: f64) -> io::Result<std::path::PathBuf> {
        let wall0 = monotonic_s() - 2.0;
        write_file(name, &file_bytes([1.0, 10.0, wall0, scale], [0.0; 4]))
    }

    /// max-physical-lab/stewart-platform-2-0#1485: the loop's time is link time, not the daemon's wall clock.
    #[test]
    fn a_tick_is_timed_on_link_time_at_the_scale_the_file_runs() -> io::Result<()> {
        let path = running_at("tick-scale", 0.25)?;
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path)?));
        let (t, raw) = link.tick_pair();
        let wall = link.wall_s();
        std::fs::remove_file(&path)?;
        assert!((t - 10.5).abs() < 0.05, "link time {t}, expected ~10.5");
        assert_eq!(t, raw, "a readable file: the carried time is the one read");
        assert!(
            wall < 0.05 && (t - wall).abs() > 10.0,
            "wall {wall} is not the tick's clock"
        );
        assert_eq!(link.scale_hint(), 0.25);
        Ok(())
    }

    #[test]
    fn with_no_clock_file_a_tick_is_timed_on_the_wall() {
        let mut link = LinkTime::new(Instant::now(), None);
        let (t, raw) = link.tick_pair();
        assert!((t - link.wall_s()).abs() < 0.01 && raw.is_finite());
        assert_eq!(link.scale_hint(), 1.0);
    }

    /// A file that cannot be read: the loop's time carries on (from the wall until a read, then from the last one read), while the time a
    /// status is judged at is NaN, as before.
    #[test]
    fn an_unreadable_file_keeps_the_loops_time_but_not_the_judged_time() -> io::Result<()> {
        let path = running_at("tick-gap", 0.25)?;
        let holder = File::open(&path)?;
        assert!(lock(holder.as_raw_fd(), Duration::ZERO)?);
        let mut link = LinkTime::new(
            Instant::now(),
            Some(LinkClock::open_with_first_wait(
                &path,
                Duration::ZERO,
                &Floor::default(),
            )?),
        );
        let (t, raw) = link.tick_pair();
        assert!(
            raw.is_nan() && t.is_finite(),
            "unreadable: judged {raw}, carried {t}"
        );
        unlock(holder.as_raw_fd());
        drop(holder);
        let (t, raw) = link.tick_pair();
        std::fs::remove_file(&path)?;
        assert!(
            raw.is_finite() && (t - 10.5).abs() < 0.05,
            "readable again: {t}"
        );
        Ok(())
    }

    /// A time carried through read errors goes on from the last time read at the scale last seen, so it never goes back while the errors last;
    /// the file read again is the time (it may be behind the carried one: the loop reads that as a clock that resumed, `rt_loop::clock_resumed`).
    #[test]
    fn a_carried_time_goes_on_through_read_errors_and_the_file_read_again_is_the_time()
    -> io::Result<()> {
        let path = running_at("tick-carried", 0.25)?;
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path)?));
        let (first, _) = link.tick_pair();
        // the file is cut short (the write the host does in place): the reads fail, and the loop's time is carried on
        std::fs::OpenOptions::new()
            .write(true)
            .open(&path)?
            .set_len(0)?;
        let (a, raw) = link.tick_pair();
        thread::sleep(Duration::from_millis(100));
        let (b, _) = link.tick_pair();
        thread::sleep(Duration::from_millis(100));
        let (c, _) = link.tick_pair();
        assert!(raw.is_nan(), "the cut file was read: {raw}");
        assert!(
            first <= a && a < b && b < c,
            "the carried time went back: {first} {a} {b} {c}"
        );
        assert!(
            (c - first - 0.05).abs() < 0.03,
            "carried on at the scale 0.25: {} link s for ~0.2 wall s",
            c - first
        );
        // the file is whole again, and says link time is behind what was carried
        let wall0 = monotonic_s() - 2.0;
        std::fs::write(&path, file_bytes([1.0, 9.0, wall0, 0.25], [0.0; 4]))?;
        let (after, raw) = link.tick_pair();
        std::fs::remove_file(&path)?;
        assert_eq!(after, raw, "the time read is the loop's time");
        assert!(
            after < c,
            "the file does not read behind: {after} against {c}"
        );
        Ok(())
    }

    /// The serial thread's silence budget (`LINK_TIMEOUT_S`, serial_io.rs): what the tests below judge a silence against.
    const BUDGET: f64 = 0.05;

    /// #1531 (1): with no clock file (REAL) a silence is judged on the wall, as before: at each pass the time since a STATUS is the
    /// wall seconds since it (`elapsed_s(origin)`, the clock it was judged on), read between the same two wall readings.
    #[test]
    fn with_no_clock_file_a_silence_is_the_wall_time_since_the_status_as_before() {
        let origin = Instant::now();
        let mut link = LinkTime::new(origin, None);
        let w0 = elapsed_s(origin);
        let heard = link.status_s();
        let w1 = elapsed_s(origin);
        let mut verdicts = Vec::new();
        for _ in 0..8 {
            thread::sleep(Duration::from_millis(10));
            let a = elapsed_s(origin);
            let silence = link.status_s() - heard;
            let b = elapsed_s(origin);
            assert!(
                a - w1 <= silence && silence <= b - w0,
                "silence {silence} is not the wall since the status: {} ..= {}",
                a - w1,
                b - w0
            );
            verdicts.push(silence > BUDGET);
        }
        assert!(
            !verdicts[0] && verdicts[7],
            "10 ms is no silence, 80 ms is: {verdicts:?}"
        );
    }

    /// A clock file whose line is at 10 link s now (scale 1) and whose emulator world, at 2 link s, last advanced (and caught up)
    /// `frozen` wall s ago: the world is stopped and the line ran on.
    fn world_stopped_for(name: &str, frozen: f64) -> io::Result<std::path::PathBuf> {
        let m = monotonic_s();
        write_file(
            name,
            &file_bytes([1.0, 10.0, m, 1.0], [1.0, 2.0, m - frozen, m - frozen]),
        )
    }

    /// #1531 (2), (3): on the emulator a stopped world holds link time, so the stop is no silence however long the wall runs on; once
    /// it has been stopped past `EMU_HANG` the hold is released (sp2-core `cap_of`), link time runs on and the silence trips at once.
    #[test]
    fn a_stopped_emulator_is_no_silence_until_emu_hang_then_it_trips() -> io::Result<()> {
        use sp2_core::linkclock::{AHEAD, EMU_HANG};
        let path = world_stopped_for("stop-held", 0.0)?;
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path)?));
        let heard = link.status_s();
        thread::sleep(Duration::from_millis(100));
        let short = link.status_s() - heard;
        std::fs::write(
            &path,
            std::fs::read(world_stopped_for("stop-near", EMU_HANG - 0.5)?)?,
        )?;
        let near = link.status_s() - heard;
        std::fs::write(
            &path,
            std::fs::read(world_stopped_for("stop-hung", EMU_HANG + 0.01)?)?,
        )?;
        let hung = link.status_s() - heard;
        for name in ["stop-held", "stop-near", "stop-hung"] {
            std::fs::remove_file(temp_path(name))?;
        }
        assert_eq!(heard, 2.0 + AHEAD, "the status was heard on the held time");
        assert!(
            short == 0.0 && near == 0.0,
            "a stop under EMU_HANG was a silence: {short} {near}"
        );
        assert!(
            hung > BUDGET && hung.is_finite(),
            "a stop past EMU_HANG was no silence: {hung}"
        );
        Ok(())
    }

    /// #1531 (4): where the clock file cannot be read the silence is judged on the time carried on at the last scale: finite, and a
    /// silence still trips (judged on the NaN `now` it never would).
    #[test]
    fn an_unreadable_clock_file_still_trips_a_silence() -> io::Result<()> {
        let path = running_at("silence-unreadable", 1.0)?;
        let mut link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path)?));
        let heard = link.status_s();
        std::fs::OpenOptions::new()
            .write(true)
            .open(&path)?
            .set_len(0)?;
        thread::sleep(Duration::from_millis(80));
        let silence = link.status_s() - heard;
        let raw = link.now();
        std::fs::remove_file(&path)?;
        assert!(raw.is_nan(), "the cut file was read: {raw}");
        assert!(
            silence.is_finite() && silence > BUDGET,
            "an 80 ms silence with the file unreadable: {silence}"
        );
        Ok(())
    }
}
