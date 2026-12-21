//! The daemon's reader of the host's link clock file (`host/base/clock.py` `Clock`, read by a process that did not make it).
//!
//! The host writes the segment and the emulator writes the progress, each under the file's `flock`. This reads both in one
//! locked read and applies `sp2_core::linkclock::link_time`. The locking follows `host/base/clockfile.py`: a read tries the lock
//! once when a value is known and returns the last value read if the lock is held (a writer's few-microsecond section must not
//! stall the status path). The first read waits `FIRST_WAIT` once; while no value is known, a read that finds the lock held
//! fails at once (a zero is never a value).

use std::fs::File;
use std::io;
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::fs::FileExt;
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use sp2_core::linkclock::{Progress, Segment, link_time};

use crate::diag::warn;
use crate::os_rt::elapsed_s;

/// Float64s in the shared file (`host/base/clock.py` `_N`): the segment [0:4], the progress [4:8], the capacity [8:12].
const FILE_FLOATS: usize = 12;
/// The segment and the progress, adjacent in the file: the bytes one locked read takes (`host/base/clockfile.py` `read_pair`).
const PAIR_BYTES: usize = 8 * 8;
/// Wall time between tries for the lock (`host/base/clockfile.py` `LOCK_POLL`).
const LOCK_POLL: Duration = Duration::from_micros(100);
/// Wall time a first read waits for the lock (`host/base/clockfile.py` `RECORD_FIRST_WAIT`).
const FIRST_WAIT: Duration = Duration::from_secs(1);

/// The host's `time.monotonic()` reading, on this platform's clock. CPython reads `mach_absolute_time` on macOS, which is
/// `CLOCK_UPTIME_RAW` (not `CLOCK_MONOTONIC`, which is offset from it), and `CLOCK_MONOTONIC` on Linux.
/// `tests/test_link_clock_golden.py` pins CPython to that clock; `the_monotonic_base_is_the_clock_cpython_reads` pins this to it.
pub fn monotonic_s() -> f64 {
    #[cfg(target_os = "macos")]
    const CLOCK: libc::clockid_t = libc::CLOCK_UPTIME_RAW;
    #[cfg(not(target_os = "macos"))]
    const CLOCK: libc::clockid_t = libc::CLOCK_MONOTONIC;
    read_clock(CLOCK)
}

/// Seconds on `clock`, or NaN when the clock cannot be read.
fn read_clock(clock: libc::clockid_t) -> f64 {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: `clock_gettime` writes one `timespec` through a pointer to a live local.
    let rc = unsafe { libc::clock_gettime(clock, &mut ts) };
    if rc != 0 {
        return f64::NAN;
    }
    ts.tv_sec as f64 + ts.tv_nsec as f64 * 1e-9
}

/// The one monotone floor a process keeps on link time: every reader sharing it returns at least the largest value any of them
/// returned, so no two readers of the host's clock file disagree about which way time has gone. Lock-free: the RT thread reads it
/// every tick, and a lock shared with the other threads would let a preempted holder stall the tick.
#[derive(Clone)]
pub struct Floor(Arc<AtomicU64>);

impl Default for Floor {
    fn default() -> Self {
        Self(Arc::new(AtomicU64::new(f64::NEG_INFINITY.to_bits())))
    }
}

impl Floor {
    /// `t` raised to the floor, and the floor becomes that.
    fn raise(&self, t: f64) -> f64 {
        let mut current = self.0.load(Ordering::Acquire);
        loop {
            let floor = f64::from_bits(current).max(t);
            match self.0.compare_exchange_weak(
                current,
                floor.to_bits(),
                Ordering::AcqRel,
                Ordering::Acquire,
            ) {
                Ok(_) => return floor,
                Err(seen) => current = seen,
            }
        }
    }
}

/// The host's link clock as a reader: the file it names, the last values read, and the monotone floor it shares.
pub struct LinkClock {
    file: File,
    /// The first read's wait for the lock, spent by that read: a first read that fails does not wait again.
    first_wait: Option<Duration>,
    last: Option<(Segment, Option<Progress>)>,
    floor: Floor,
}

impl LinkClock {
    /// Open the host's clock file with a floor of its own. It must be the file the host made: exactly `FILE_FLOATS` float64s.
    pub fn open(path: &Path) -> io::Result<Self> {
        Self::open_sharing(path, &Floor::default())
    }

    /// Open the host's clock file on the floor `floor` (the process's, for every reader of the file).
    pub fn open_sharing(path: &Path, floor: &Floor) -> io::Result<Self> {
        Self::open_with_first_wait(path, FIRST_WAIT, floor)
    }

    fn open_with_first_wait(path: &Path, first_wait: Duration, floor: &Floor) -> io::Result<Self> {
        let file = File::open(path)?;
        let len = file.metadata()?.len();
        let want = (FILE_FLOATS * 8) as u64;
        if len != want {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                format!(
                    "{}: {len} bytes, not a link clock file ({want} bytes)",
                    path.display()
                ),
            ));
        }
        Ok(Self {
            file,
            first_wait: Some(first_wait),
            last: None,
            floor: floor.clone(),
        })
    }

    /// Link time at monotonic reading `m` (the host's base): the segment's line held at the emulator's world, never backwards.
    /// NaN when `m` is NaN (the caller then treats the status as stale).
    pub fn now_at(&mut self, m: f64) -> io::Result<f64> {
        let (segment, progress) = self.read_pair()?;
        let t = link_time(segment, progress, m);
        if t.is_nan() {
            return Ok(t);
        }
        Ok(self.floor.raise(t))
    }

    /// Link time now.
    pub fn now(&mut self) -> io::Result<f64> {
        self.now_at(monotonic_s())
    }

    /// The scale (link seconds per monotonic second) of the segment the last read saw; None before any read.
    pub fn last_scale(&self) -> Option<f64> {
        self.last.as_ref().map(|(segment, _)| segment.scale)
    }

    fn read_pair(&mut self) -> io::Result<(Segment, Option<Progress>)> {
        let fd = self.file.as_raw_fd();
        let wait = self.first_wait.take().unwrap_or(Duration::ZERO);
        if lock(fd, wait)? {
            let mut buf = [0u8; PAIR_BYTES];
            let read = self.file.read_exact_at(&mut buf, 0);
            unlock(fd);
            read?;
            let values = decode(&buf);
            self.last = Some(values);
            return Ok(values);
        }
        self.last.ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::TimedOut,
                "link clock file locked for the first read and never read: its writer is stopped holding it",
            )
        })
    }
}

/// `flock(LOCK_EX | LOCK_NB)` until `wait` has passed: whether the lock was taken.
fn lock(fd: RawFd, wait: Duration) -> io::Result<bool> {
    let deadline = Instant::now() + wait;
    loop {
        // SAFETY: `flock` takes a descriptor and a flag word and touches no memory.
        if unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) } == 0 {
            return Ok(true);
        }
        let err = io::Error::last_os_error();
        if err.kind() != io::ErrorKind::WouldBlock {
            return Err(err);
        }
        if Instant::now() >= deadline {
            return Ok(false);
        }
        thread::sleep(LOCK_POLL);
    }
}

fn unlock(fd: RawFd) {
    // SAFETY: as in `lock`; releasing a lock this descriptor holds.
    let _ = unsafe { libc::flock(fd, libc::LOCK_UN) };
}

/// The segment and the progress out of the pair's 8 float64s (native order, as the host writes them). A progress version of
/// zero is no progress (`host/base/clock.py` `_both`).
fn decode(buf: &[u8; PAIR_BYTES]) -> (Segment, Option<Progress>) {
    let (chunks, _) = buf.as_chunks::<8>();
    let mut v = [0.0_f64; 8];
    for (slot, chunk) in v.iter_mut().zip(chunks) {
        *slot = f64::from_ne_bytes(*chunk);
    }
    let segment = Segment {
        link0: v[1],
        wall0: v[2],
        scale: v[3],
    };
    let progress = (v[4] != 0.0).then_some(Progress {
        world: v[5],
        advanced: v[6],
        caught: v[7],
    });
    (segment, progress)
}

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

/// The 12 float64s the host writes, in native order: segment [version, link0, wall0, scale], progress [version, world, advanced, caught],
/// capacity (unused here). The one writer of the file's layout the daemon's tests share.
#[cfg(test)]
pub(crate) fn file_bytes(segment: [f64; 4], progress: [f64; 4]) -> Vec<u8> {
    let capacity = [0.0_f64; 4];
    segment
        .iter()
        .chain(progress.iter())
        .chain(capacity.iter())
        .flat_map(|v| v.to_ne_bytes())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_path(name: &str) -> std::path::PathBuf {
        std::env::temp_dir().join(format!("sp2-link-clock-{}-{name}", std::process::id()))
    }

    fn write_file(name: &str, bytes: &[u8]) -> io::Result<std::path::PathBuf> {
        let path = temp_path(name);
        std::fs::write(&path, bytes)?;
        Ok(path)
    }

    /// A segment with link0 0 at wall0 100, scale 1: link time is the wall s since 100.
    const SEG: [f64; 4] = [1.0, 0.0, 100.0, 1.0];

    #[test]
    fn the_segment_line_when_nothing_was_published() -> io::Result<()> {
        let path = write_file("line", &file_bytes(SEG, [0.0; 4]))?;
        let mut clock = LinkClock::open(&path)?;
        let t = clock.now_at(103.5);
        std::fs::remove_file(&path)?;
        assert_eq!(t?, 3.5);
        Ok(())
    }

    #[test]
    fn a_starved_world_holds_link_time_at_world_plus_ahead() -> io::Result<()> {
        // Progress: version 1, world 3.0, advanced and caught at 103.4 (recent): the line at 103.5 is past the cap.
        let path = write_file("capped", &file_bytes(SEG, [1.0, 3.0, 103.4, 103.4]))?;
        let mut clock = LinkClock::open(&path)?;
        let t = clock.now_at(103.5);
        std::fs::remove_file(&path)?;
        assert_eq!(t?, 3.0 + sp2_core::linkclock::AHEAD);
        Ok(())
    }

    #[test]
    fn link_time_never_goes_backwards() -> io::Result<()> {
        let path = write_file("monotone", &file_bytes(SEG, [0.0; 4]))?;
        let mut clock = LinkClock::open(&path)?;
        let ahead = clock.now_at(103.5);
        let behind = clock.now_at(103.0);
        std::fs::remove_file(&path)?;
        assert_eq!(ahead?, 3.5);
        assert_eq!(behind?, 3.5);
        Ok(())
    }

    #[test]
    fn raise_keeps_the_largest_value_across_negative_and_positive_times() {
        let floor = Floor::default();
        let kept: Vec<f64> = [-10.0, -7.0, 3.5, 2.0]
            .into_iter()
            .map(|t| floor.raise(t))
            .collect();
        assert_eq!(kept, [-10.0, -7.0, 3.5, 3.5]);
    }

    #[test]
    fn readers_of_one_file_in_one_process_share_one_floor() -> io::Result<()> {
        let path = write_file("shared", &file_bytes(SEG, [0.0; 4]))?;
        let floor = Floor::default();
        let mut ahead_reader = LinkClock::open_sharing(&path, &floor)?;
        let mut behind_reader = LinkClock::open_sharing(&path, &floor)?;
        let ahead = ahead_reader.now_at(103.5);
        // the line steps back to -7 at 103.0: a reader that never saw 3.5 must not return less than one that did
        std::fs::write(&path, file_bytes([1.0, -10.0, 100.0, 1.0], [0.0; 4]))?;
        let behind = behind_reader.now_at(103.0);
        std::fs::remove_file(&path)?;
        assert_eq!(ahead?, 3.5);
        assert_eq!(behind?, 3.5);
        Ok(())
    }

    #[test]
    fn a_nan_reading_is_nan_and_leaves_the_floor_alone() -> io::Result<()> {
        let path = write_file("nan", &file_bytes(SEG, [0.0; 4]))?;
        let mut clock = LinkClock::open(&path)?;
        let first = clock.now_at(101.0);
        let nan = clock.now_at(f64::NAN);
        let after = clock.now_at(101.5);
        std::fs::remove_file(&path)?;
        assert_eq!(first?, 1.0);
        assert!(nan?.is_nan());
        assert_eq!(after?, 1.5);
        Ok(())
    }

    #[test]
    fn a_held_lock_gives_the_last_values_read() -> io::Result<()> {
        let path = write_file("held", &file_bytes(SEG, [0.0; 4]))?;
        let mut clock = LinkClock::open(&path)?;
        clock.now_at(101.0)?;
        // Another open file description holds the lock, as the host's writer does for a few microseconds.
        let holder = File::open(&path)?;
        assert!(lock(holder.as_raw_fd(), Duration::ZERO)?);
        let t = clock.now_at(102.0);
        unlock(holder.as_raw_fd());
        drop(holder);
        std::fs::remove_file(&path)?;
        assert_eq!(t?, 2.0);
        Ok(())
    }

    #[test]
    fn a_first_read_under_a_held_lock_fails_after_the_wait() -> io::Result<()> {
        let path = write_file("never", &file_bytes(SEG, [0.0; 4]))?;
        let holder = File::open(&path)?;
        assert!(lock(holder.as_raw_fd(), Duration::ZERO)?);
        let mut clock =
            LinkClock::open_with_first_wait(&path, Duration::from_millis(20), &Floor::default())?;
        let read = clock.now_at(101.0);
        unlock(holder.as_raw_fd());
        drop(holder);
        std::fs::remove_file(&path)?;
        assert!(read.is_err());
        Ok(())
    }

    #[test]
    fn a_file_that_is_not_a_link_clock_is_refused() -> io::Result<()> {
        let path = write_file("short", &[0u8; 40])?;
        let refused = LinkClock::open(&path).is_err();
        std::fs::remove_file(&path)?;
        assert!(refused);
        Ok(())
    }

    #[test]
    fn the_monotonic_base_is_finite_and_non_decreasing() {
        let a = monotonic_s();
        let b = monotonic_s();
        assert!(a.is_finite() && a > 0.0);
        assert!(b >= a);
    }

    #[test]
    fn the_monotonic_base_is_the_clock_cpython_reads() {
        // CPython's time.monotonic() reads this clock; tests/test_link_clock_golden.py pins CPython to it.
        #[cfg(target_os = "macos")]
        let expected = libc::CLOCK_UPTIME_RAW;
        #[cfg(not(target_os = "macos"))]
        let expected = libc::CLOCK_MONOTONIC;
        let before = read_clock(expected);
        let ours = monotonic_s();
        let after = read_clock(expected);
        assert!(
            before <= ours && ours <= after,
            "monotonic_s {ours} is outside [{before}, {after}]"
        );
    }

    #[test]
    fn a_nan_reading_with_progress_is_nan_and_leaves_the_floor_alone() -> io::Result<()> {
        // Progress present, so the cap applies: a NaN reading must come back as NaN, not as the cap.
        let path = write_file("nan-progress", &file_bytes(SEG, [1.0, 3.0, 103.4, 103.4]))?;
        let mut clock = LinkClock::open(&path)?;
        let nan = clock.now_at(f64::NAN);
        let after = clock.now_at(101.0);
        std::fs::remove_file(&path)?;
        assert!(nan?.is_nan());
        assert_eq!(after?, 1.0);
        Ok(())
    }

    #[test]
    fn a_failed_first_read_does_not_wait_again() -> io::Result<()> {
        let path = write_file("again", &file_bytes(SEG, [0.0; 4]))?;
        let holder = File::open(&path)?;
        assert!(lock(holder.as_raw_fd(), Duration::ZERO)?);
        let mut clock =
            LinkClock::open_with_first_wait(&path, Duration::from_millis(200), &Floor::default())?;
        let started = Instant::now();
        let first = clock.now_at(101.0);
        let first_took = started.elapsed();
        let started = Instant::now();
        let second = clock.now_at(101.0);
        let second_took = started.elapsed();
        unlock(holder.as_raw_fd());
        drop(holder);
        std::fs::remove_file(&path)?;
        assert!(first.is_err() && second.is_err());
        assert!(
            first_took >= Duration::from_millis(150),
            "the first read waits for the lock: {first_took:?}"
        );
        assert!(
            second_took < Duration::from_millis(100),
            "the second read fails at once: {second_took:?}"
        );
        Ok(())
    }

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
