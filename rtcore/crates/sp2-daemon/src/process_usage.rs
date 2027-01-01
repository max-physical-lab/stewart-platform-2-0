//! The daemon's own counters, read at the link watch's looks (#1272): page faults and context switches from `getrusage`, and the core
//! wait from the kernel where it gives it (macOS). The watch is the only reader of them.

/// The daemon's counters at a look: page faults, context switches, and the core wait where the kernel says it (macOS).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Usage {
    pub majflt: u64,
    pub csw: u64,
    pub core_wait_s: Option<f64>,
}

/// The growth of the counters over a silence.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Counters {
    pub majflt: u64,
    pub csw: u64,
    pub core_wait_ms: Option<f64>,
}

impl Usage {
    /// The counters' growth from `earlier` to this reading. Faults and switches only grow, so their difference is never negative. A core
    /// wait that reads lower than before is not measured (None), not 0: the kernel's two readings are then inconsistent.
    pub fn since(self, earlier: Usage) -> Counters {
        Counters {
            majflt: self.majflt.saturating_sub(earlier.majflt),
            csw: self.csw.saturating_sub(earlier.csw),
            core_wait_ms: match (self.core_wait_s, earlier.core_wait_s) {
                (Some(now), Some(then)) if now >= then => Some((now - then) * 1e3),
                _ => None,
            },
        }
    }
}

/// Reads the daemon's counters: `getrusage` for faults and switches, and the core wait where the kernel gives it (`mach`).
pub struct Meter {
    timebase: Option<(u32, u32)>,
}

impl Default for Meter {
    fn default() -> Self {
        Self {
            timebase: mach::timebase(),
        }
    }
}

impl Meter {
    pub fn read(&self) -> Usage {
        // SAFETY: an all-zero rusage is a valid value of the struct.
        let mut ru: libc::rusage = unsafe { std::mem::zeroed() };
        // SAFETY: `ru` is valid and writable for the call, and RUSAGE_SELF is a valid `who`: getrusage fails only on a bad one or pointer.
        unsafe { libc::getrusage(libc::RUSAGE_SELF, &raw mut ru) };
        Usage {
            majflt: ru.ru_majflt.max(0) as u64,
            csw: (ru.ru_nvcsw + ru.ru_nivcsw).max(0) as u64,
            core_wait_s: self
                .timebase
                .and_then(|(numer, denom)| mach::runnable_s(numer, denom)),
        }
    }
}

/// macOS's core wait, as host/base/stallctx.py reads it: the time this process's threads stood runnable without a core, from
/// `proc_pid_rusage`'s runnable time (which counts running too) less user and system time.
#[cfg(target_os = "macos")]
mod mach {
    use std::ffi::c_int;

    #[repr(C)]
    struct Timebase {
        numer: u32,
        denom: u32,
    }

    unsafe extern "C" {
        fn mach_timebase_info(info: *mut Timebase) -> c_int;
        fn proc_pid_rusage(pid: c_int, flavor: c_int, buffer: *mut u64) -> c_int;
    }

    /// `RUSAGE_INFO_V4`: 37 words of `rusage_info_v4` (its uuid, then 35 counters). User and system time are words 2 and 3, the
    /// runnable time the last.
    const RUSAGE_INFO_V4: c_int = 4;
    const WORDS: usize = 37;
    const USER: usize = 2;
    const SYSTEM: usize = 3;
    const RUNNABLE: usize = 36;

    pub fn timebase() -> Option<(u32, u32)> {
        let mut tb = Timebase { numer: 0, denom: 0 };
        // SAFETY: `tb` is a valid, writable mach_timebase_info_data_t for the call.
        let rc = unsafe { mach_timebase_info(&raw mut tb) };
        (rc == 0 && tb.denom != 0).then_some((tb.numer, tb.denom))
    }

    /// The core wait in seconds. The three fields are mach ticks (measured on macOS: a 1 s busy loop moved user time by 23,975,872 ticks at
    /// timebase 125/3, and the runnable time by the same span), so the wait is their difference times the timebase.
    pub fn runnable_s(numer: u32, denom: u32) -> Option<f64> {
        let pid = c_int::try_from(std::process::id()).ok()?;
        let mut info = [0u64; WORDS];
        // SAFETY: `info` holds WORDS u64s, the size proc_pid_rusage writes for RUSAGE_INFO_V4 (flavor 4).
        let rc = unsafe { proc_pid_rusage(pid, RUSAGE_INFO_V4, info.as_mut_ptr()) };
        if rc != 0 {
            return None;
        }
        let mach = info[RUNNABLE]
            .checked_sub(info[USER])?
            .checked_sub(info[SYSTEM])?;
        Some(mach as f64 * f64::from(numer) / f64::from(denom) / 1e9)
    }
}

/// Off macOS the kernel does not give the core wait: it is not measured, and reported as None.
#[cfg(not(target_os = "macos"))]
mod mach {
    pub fn timebase() -> Option<(u32, u32)> {
        None
    }

    pub fn runnable_s(_numer: u32, _denom: u32) -> Option<f64> {
        None
    }
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    fn usage(majflt: u64, csw: u64, core_wait_s: Option<f64>) -> Usage {
        Usage {
            majflt,
            csw,
            core_wait_s,
        }
    }

    #[test]
    fn the_growth_is_the_difference_and_no_core_wait_unless_both_readings_have_one() {
        let grown = usage(7, 12, Some(1.5)).since(usage(4, 10, Some(1.0)));
        assert_eq!((grown.majflt, grown.csw), (3, 2));
        assert!(
            grown
                .core_wait_ms
                .is_some_and(|ms| (ms - 500.0).abs() < 1e-9),
            "{grown:?}"
        );
        assert_eq!(
            usage(1, 1, None).since(usage(0, 0, Some(0.0))).core_wait_ms,
            None
        );
        assert_eq!(
            usage(1, 1, Some(2.0)).since(usage(0, 0, None)).core_wait_ms,
            None
        );
    }

    #[test]
    fn faults_and_switches_never_read_negative() {
        let back = usage(1, 1, Some(1.0)).since(usage(5, 9, Some(3.0)));
        assert_eq!((back.majflt, back.csw), (0, 0));
    }

    #[test]
    fn a_core_wait_that_reads_lower_than_before_is_not_measured_and_not_zero() {
        let back = usage(1, 1, Some(1.0)).since(usage(5, 9, Some(3.0)));
        assert_eq!(back.core_wait_ms, None, "{back:?}");
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn the_kernel_gives_the_core_wait_on_macos() {
        let read = Meter::default().read();
        assert!(read.core_wait_s.is_some_and(|s| s >= 0.0), "{read:?}");
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn off_macos_the_core_wait_is_not_measured() {
        assert_eq!(Meter::default().read().core_wait_s, None);
    }
}
