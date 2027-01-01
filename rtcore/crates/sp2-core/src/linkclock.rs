//! The link clock's rule (`host/base/clock.py` `Clock.now`), as pure arithmetic.
//!
//! Link time is the segment's line, `link0 + (monotonic - wall0) * scale`, held at the emulator's world + `AHEAD` while the
//! emulator is behind: a starved emulator slows the emulated system instead of expiring its budgets. The hold is released when
//! the world has been silent for `EMU_HANG` or behind without catching up for `HOLD_MAX`. Without a progress record (the real
//! machine never publishes one) link time is the segment's line itself.
//!
//! `sp2-daemon` reads the shared file itself (`link_clock.rs`) and applies this rule; the Python `Clock` is the reference, and
//! `rtcore/testdata/link_clock_golden.json` is the agreement both sides are tested against.

/// Link seconds the link time may run ahead of the emulator's world before it is held (`host/base/clock.py` AHEAD).
pub const AHEAD: f64 = 0.002;

/// Wall seconds without the emulator's world advancing before the hold is released (`host/base/clock.py` EMU_HANG).
pub const EMU_HANG: f64 = 8.0;

/// Wall seconds the world may stay behind without catching up before the hold is released (`host/base/clock.py` HOLD_MAX = EMU_HANG).
pub const HOLD_MAX: f64 = EMU_HANG;

/// The segment record `[version, link0, wall0, scale]` with the version dropped: link time is `link0 + (m - wall0) * scale`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Segment {
    pub link0: f64,
    pub wall0: f64,
    pub scale: f64,
}

/// The progress record `[version, world, advanced, caught]` with the version dropped: the emulator's world in link time, the
/// monotonic instant the world last advanced, and the instant it was last caught up with the segment's line.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Progress {
    pub world: f64,
    pub advanced: f64,
    pub caught: f64,
}

/// The cap on link time at monotonic `m` (`host/base/clock.py` `_cap_of`): `world + AHEAD` while the world advanced within `EMU_HANG`
/// and was caught up within `HOLD_MAX`; `None` (no cap) when nothing was published or the hold is released.
pub fn cap_of(progress: Option<Progress>, m: f64) -> Option<f64> {
    let p = progress?;
    if m - p.advanced > EMU_HANG || m - p.caught > HOLD_MAX {
        None
    } else {
        Some(p.world + AHEAD)
    }
}

/// Link time at monotonic `m`, before the monotone guard that `Clock.now` keeps per process: `min(segment line, cap)`. NaN when
/// the line is NaN (a NaN `m` or segment), as `Clock.now` returns NaN there. With progress, `cap_of` would otherwise win: its NaN
/// comparisons are false, so it returns the cap, and `f64::min` returns the non-NaN operand.
pub fn link_time(seg: Segment, progress: Option<Progress>, m: f64) -> f64 {
    let line = seg.link0 + (m - seg.wall0) * seg.scale;
    if line.is_nan() {
        return f64::NAN;
    }
    match cap_of(progress, m) {
        None => line,
        Some(cap) => line.min(cap),
    }
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    const SEG: Segment = Segment {
        link0: 0.0,
        wall0: 100.0,
        scale: 1.0,
    };

    fn fresh(world: f64, at: f64) -> Option<Progress> {
        Some(Progress {
            world,
            advanced: at,
            caught: at,
        })
    }

    #[test]
    fn no_progress_is_the_segment_line() {
        assert_eq!(link_time(SEG, None, 103.5), 3.5);
    }

    #[test]
    fn a_starved_world_caps_link_time_at_world_plus_ahead() {
        // The line is at 3.5, the world at 3.0: the link time holds at the world + AHEAD.
        assert_eq!(link_time(SEG, fresh(3.0, 103.4), 103.5), 3.0 + AHEAD);
    }

    #[test]
    fn a_world_ahead_of_the_line_does_not_pull_link_time_forward() {
        // Line at 0.001 (below the cap at 3.002): the line itself.
        assert!((link_time(SEG, fresh(3.0, 100.0), 100.001) - 0.001).abs() < 1e-9);
    }

    #[test]
    fn a_silent_world_releases_the_cap_after_emu_hang() {
        let p = Some(Progress {
            world: 3.0,
            advanced: 90.0,
            caught: 103.4,
        });
        assert_eq!(cap_of(p, 103.5), None);
        assert_eq!(link_time(SEG, p, 103.5), 3.5);
    }

    #[test]
    fn a_world_behind_for_hold_max_releases_the_cap() {
        let p = Some(Progress {
            world: 3.0,
            advanced: 103.4,
            caught: 90.0,
        });
        assert_eq!(cap_of(p, 103.5), None);
        assert_eq!(link_time(SEG, p, 103.5), 3.5);
    }

    #[test]
    fn the_bounds_are_inclusive_of_the_hold() {
        // Exactly EMU_HANG since the advance still holds; a hair past it releases.
        assert_eq!(cap_of(fresh(3.0, 100.0), 108.0), Some(3.0 + AHEAD));
        assert_eq!(cap_of(fresh(3.0, 100.0), 108.000_001), None);
    }

    #[test]
    fn scale_applies_to_the_line() {
        let seg = Segment {
            link0: 5.0,
            wall0: 100.0,
            scale: 0.25,
        };
        // Line at 104 s: 5 + 4 * 0.25 = 6.0, capped at 5.5 + AHEAD.
        assert_eq!(link_time(seg, fresh(5.5, 103.9), 104.0), 5.5 + AHEAD);
    }

    #[test]
    fn a_nan_reading_is_nan_with_progress_too() {
        // With progress the cap applies, and its NaN comparisons are false: without the guard the cap would come back.
        assert!(link_time(SEG, fresh(3.0, 103.4), f64::NAN).is_nan());
        assert!(link_time(SEG, None, f64::NAN).is_nan());
        let nan_segment = Segment {
            link0: f64::NAN,
            ..SEG
        };
        assert!(link_time(nan_segment, fresh(3.0, 103.4), 103.5).is_nan());
    }
}
