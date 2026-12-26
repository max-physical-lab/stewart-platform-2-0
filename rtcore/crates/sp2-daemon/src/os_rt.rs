//! OS-level real-time thread scheduling and monotonic clock helpers.
//!
//! A thread asks for its class as it starts. That the class was accepted
//! says nothing about the priority it gives, so the startup log says what
//! the thread runs at, and when that is less than the class stands for:
//!
//! - real-time, a period to keep: `rt-tick` (800 Hz control) and
//!   `serial-io` (the link thread whose stall ages STATUS past the drive
//!   limit, #1699);
//! - the class of the hub that started the daemon (`HubClass`): the IPC
//!   thread (the pose targets and a Stop), `sig-watch` (the stop of a
//!   shutdown) and `link-watch` (it tells how long the daemon's threads
//!   stood still, so it stands where they do). Below the hub they waited
//!   for a core behind every job of a loaded machine (#1990);
//! - the default class, asked for by nobody: `raw-log`, `raw-seal`.
//!
//! macOS refuses `SCHED_FIFO` to unprivileged processes; the real-time
//! class such a process can obtain is the Mach time-constraint policy
//! (`thread_policy_set`, TN2169), entered at `QOS_CLASS_USER_INTERACTIVE`.
//! Linux: best-effort `SCHED_FIFO` + `mlockall`; nothing for the hub's class.

use std::io;
use std::thread::{self, JoinHandle};
use std::time::Instant;

use crate::diag::warn;

/// Monotonic seconds elapsed since `origin`.
#[inline]
pub fn elapsed_s(origin: Instant) -> f64 {
    origin.elapsed().as_secs_f64()
}

/// What macOS schedules a raised thread and one with a time constraint at;
/// a default thread runs at 31.
const RAISED: i32 = 37;
const REAL_TIME: i32 = 97;

/// Promote the calling thread (`rt-tick`, periodic at `rate_hz`).
pub fn promote_rt_tick(rate_hz: f64) {
    let period_s = 1.0 / rate_hz.max(1.0);
    tell(
        "rt-tick",
        REAL_TIME,
        promote_platform(period_s, 0.5 * period_s, period_s),
    );
}

/// Promote the calling thread (`serial-io`, paced by its 1 ms poll).
pub fn promote_serial_io() {
    tell("serial-io", REAL_TIME, serial_io_class());
}

fn serial_io_class() -> Result<String, String> {
    promote_platform(0.001, 0.0005, 0.001)
}

/// What the threads of the hub that started the daemon run at: those of a
/// REAL hub are raised above the machine's other work, a SIM hub's stay
/// below them at the default class (`core/threadqos.py`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HubClass {
    Raised,
    Default,
}

impl HubClass {
    /// Puts the calling thread, `name`, in it.
    pub fn join(self, name: &str) {
        match self {
            Self::Raised => tell(name, RAISED, raised()),
            Self::Default => warn(&format!(
                "sp2-daemon {name}: at the default class, as its hub"
            )),
        }
    }

    /// A thread `name` that is in it from its first line on.
    pub fn spawn(
        self,
        name: &'static str,
        run: impl FnOnce() + Send + 'static,
    ) -> io::Result<JoinHandle<()>> {
        thread::Builder::new()
            .name(name.to_string())
            .spawn(move || {
                self.join(name);
                run();
            })
    }
}

/// `Ok(class)` names the scheduling class accepted; `Err` names what was
/// obtained before the failure. The thread runs on either way.
fn tell(name: &str, least: i32, got: Result<String, String>) {
    match got.and_then(|class| runs_at(class, least)) {
        Ok(class) => warn(&format!("sp2-daemon {name}: scheduling class {class}")),
        Err(msg) => warn(&format!(
            "sp2-daemon {name}: {msg} (continuing without the class it asked for)"
        )),
    }
}

/// Whether the calling thread, whose `class` was accepted, runs at `least`:
/// a process that an application started stays at 31 whatever it asks for,
/// and one in the background band at 4 (#1971).
#[cfg(target_os = "macos")]
fn runs_at(class: String, least: i32) -> Result<String, String> {
    // SAFETY: the calling thread's own port, a local buffer and its size;
    // all zeros is a valid `thread_extended_info`.
    let got = unsafe {
        let mut info: libc::thread_extended_info = std::mem::zeroed();
        let mut count = libc::THREAD_EXTENDED_INFO_COUNT;
        let me = libc::pthread_mach_thread_np(libc::pthread_self());
        let out = (&raw mut info).cast();
        match libc::thread_info(me, libc::THREAD_EXTENDED_INFO as u32, out, &mut count) {
            libc::KERN_SUCCESS => info.pth_priority,
            rc => return Err(format!("{class}, but thread_info failed ({rc})")),
        }
    };
    if got < least {
        return Err(format!(
            "{class}, but it runs at priority {got}, not {least}"
        ));
    }
    Ok(format!("{class}, priority {got}"))
}

#[cfg(not(target_os = "macos"))]
fn runs_at(class: String, _least: i32) -> Result<String, String> {
    Ok(class)
}

/// Seconds to Mach absolute-time units under a `mach_timebase_info` ratio.
#[cfg(any(target_os = "macos", test))]
fn mach_units(secs: f64, numer: u32, denom: u32) -> u32 {
    if numer == 0 || secs <= 0.0 {
        return 0;
    }
    (secs * f64::from(denom) / f64::from(numer) * 1e9 + 0.5) as u32
}

#[cfg(target_os = "macos")]
fn raised() -> Result<String, String> {
    // XNU caps a daemon's user-interactive QoS at user-initiated
    // (task_policy.c). Ask for the same class as the REAL hub.
    enter(libc::qos_class_t::QOS_CLASS_USER_INITIATED)
}

#[cfg(not(target_os = "macos"))]
fn raised() -> Result<String, String> {
    Ok("default scheduler class (no promotion on this platform)".to_string())
}

#[cfg(target_os = "macos")]
fn enter(class: libc::qos_class_t) -> Result<String, String> {
    // SAFETY: a call on the calling thread itself, no pointers.
    match unsafe { libc::pthread_set_qos_class_self_np(class, 0) } {
        0 => Ok(format!("{class:?}")),
        rc => Err(format!("pthread_set_qos_class_self_np failed ({rc})")),
    }
}

#[cfg(target_os = "macos")]
fn promote_platform(
    period_s: f64,
    computation_s: f64,
    constraint_s: f64,
) -> Result<String, String> {
    #[repr(C)]
    struct MachTimebaseInfo {
        numer: u32,
        denom: u32,
    }

    #[repr(C)]
    struct ThreadTimeConstraintPolicy {
        period: u32,
        computation: u32,
        constraint: u32,
        preemptible: i32,
    }

    const THREAD_TIME_CONSTRAINT_POLICY: u32 = 2;

    unsafe extern "C" {
        fn mach_timebase_info(info: *mut MachTimebaseInfo) -> i32;
        fn pthread_mach_thread_np(thread: libc::pthread_t) -> u32;
        fn thread_policy_set(
            thread: u32,
            flavor: u32,
            policy_info: *const ThreadTimeConstraintPolicy,
            count: u32,
        ) -> i32;
    }

    let entered = enter(libc::qos_class_t::QOS_CLASS_USER_INTERACTIVE)?;
    // SAFETY: POSIX/Mach thread-self calls with valid stack pointers.
    // `pthread_mach_thread_np` borrows the thread port without incrementing send rights.
    unsafe {
        let mut tb = MachTimebaseInfo { numer: 1, denom: 1 };
        let rc_tb = mach_timebase_info(&mut tb);
        if rc_tb != 0 || tb.numer == 0 {
            return Err(format!(
                "got {entered}; mach_timebase_info failed ({rc_tb})"
            ));
        }
        let pol = ThreadTimeConstraintPolicy {
            period: mach_units(period_s, tb.numer, tb.denom),
            computation: mach_units(computation_s, tb.numer, tb.denom),
            constraint: mach_units(constraint_s, tb.numer, tb.denom),
            preemptible: 0,
        };
        let mach_tid = pthread_mach_thread_np(libc::pthread_self());
        let kr = thread_policy_set(mach_tid, THREAD_TIME_CONSTRAINT_POLICY, &pol, 4);
        if kr != 0 {
            return Err(format!(
                "got {entered}; thread_policy_set(time_constraint) failed ({kr})"
            ));
        }
    }
    Ok(format!(
        "{entered} + THREAD_TIME_CONSTRAINT_POLICY (period {:.3} ms)",
        period_s * 1e3
    ))
}

#[cfg(target_os = "linux")]
fn promote_platform(
    _period_s: f64,
    _computation_s: f64,
    _constraint_s: f64,
) -> Result<String, String> {
    // SAFETY: best-effort mlockall + SCHED_FIFO on calling thread.
    unsafe {
        let mlock = if libc::mlockall(libc::MCL_CURRENT | libc::MCL_FUTURE) == 0 {
            "mlockall held".to_string()
        } else {
            format!("mlockall failed ({})", std::io::Error::last_os_error())
        };
        let pmin = libc::sched_get_priority_min(libc::SCHED_FIFO);
        let pmax = libc::sched_get_priority_max(libc::SCHED_FIFO);
        let prio = if pmin >= 0 && pmax >= pmin {
            80.clamp(pmin, pmax)
        } else {
            50
        };
        let param = libc::sched_param {
            sched_priority: prio,
        };
        let rc = libc::pthread_setschedparam(libc::pthread_self(), libc::SCHED_FIFO, &param);
        if rc != 0 {
            return Err(format!(
                "{mlock}; pthread_setschedparam(SCHED_FIFO) failed ({rc})"
            ));
        }
        Ok(format!("SCHED_FIFO priority {prio} + {mlock}"))
    }
}

#[cfg(not(any(target_os = "macos", target_os = "linux")))]
fn promote_platform(
    _period_s: f64,
    _computation_s: f64,
    _constraint_s: f64,
) -> Result<String, String> {
    Ok("default scheduler class (no promotion on this platform)".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mach_units_converts_seconds_by_the_timebase_ratio() {
        // Apple silicon timebase 125/3: 1.25 ms is 30000 mach units.
        assert_eq!(mach_units(0.00125, 125, 3), 30_000);
        assert_eq!(mach_units(0.001, 1, 1), 1_000_000);
        assert_eq!(mach_units(0.0, 125, 3), 0);
        assert_eq!(mach_units(0.001, 0, 1), 0);
    }

    #[cfg(target_os = "macos")]
    fn time_constraint() -> (libc::thread_time_constraint_policy, libc::boolean_t) {
        let mut count = libc::THREAD_TIME_CONSTRAINT_POLICY_COUNT;
        let mut get_default = 0;
        let mut pol = libc::thread_time_constraint_policy {
            period: 0,
            computation: 0,
            constraint: 0,
            preemptible: 0,
        };
        // SAFETY: our own thread port and a buffer of the declared size.
        let kr = unsafe {
            libc::thread_policy_get(
                libc::pthread_mach_thread_np(libc::pthread_self()),
                libc::THREAD_TIME_CONSTRAINT_POLICY as u32,
                (&raw mut pol).cast(),
                &mut count,
                &mut get_default,
            )
        };
        assert_eq!(kr, 0, "thread_policy_get(time_constraint) failed ({kr})");
        (pol, get_default)
    }

    #[cfg(target_os = "macos")]
    fn check_hub_class(name: &str, hub: HubClass) {
        use libc::qos_class_t::*;
        let want = match hub {
            HubClass::Raised => QOS_CLASS_USER_INITIATED,
            HubClass::Default => QOS_CLASS_DEFAULT,
        };
        let mut got = QOS_CLASS_UNSPECIFIED;
        let mut relative = 0;
        // SAFETY: our own pthread and writable local outputs.
        let rc = unsafe {
            libc::pthread_get_qos_class_np(libc::pthread_self(), &mut got, &mut relative)
        };
        assert_eq!(rc, 0, "{name}: pthread_get_qos_class_np");
        assert_eq!((got as u32, relative), (want as u32, 0), "{name}");
        let (_, get_default) = time_constraint();
        assert_ne!(get_default, 0, "{name} is real-time");
    }

    #[cfg(target_os = "linux")]
    fn scheduler() -> i32 {
        // SAFETY: pid 0 queries the calling thread.
        let policy = unsafe { libc::sched_getscheduler(0) };
        assert!(
            policy >= 0,
            "sched_getscheduler: {}",
            io::Error::last_os_error()
        );
        policy
    }

    /// Two QoS requests can both run at 37. Check the request at entry
    /// alongside the seven effective priorities in tests/test_thread_qos.py.
    #[cfg(any(target_os = "macos", target_os = "linux"))]
    #[test]
    fn stop_and_watch_threads_start_in_the_hub_class() -> io::Result<()> {
        #[cfg(target_os = "linux")]
        let inherited = scheduler();

        for hub in [HubClass::Raised, HubClass::Default] {
            for name in ["ipc-bridge", "link-watch", "sig-watch"] {
                #[cfg(target_os = "macos")]
                let check = move || check_hub_class(name, hub);
                #[cfg(target_os = "linux")]
                let check = move || assert_eq!(scheduler(), inherited, "{name}");
                let worker = if name == "ipc-bridge" {
                    thread::Builder::new().name(name.into()).spawn(move || {
                        hub.join(name);
                        check();
                    })?
                } else {
                    hub.spawn(name, check)?
                };
                assert!(worker.join().is_ok(), "{name} ({hub:?})");
            }
        }
        Ok(())
    }

    /// The #1699 contract: an unprivileged macOS thread can obtain the
    /// time-constraint class (SCHED_FIFO is refused there). The policy is
    /// read back from the kernel, not trusted from the returned string: a
    /// promotion that never called `thread_policy_set` must fail here.
    #[cfg(target_os = "macos")]
    #[test]
    fn serial_io_promotion_obtains_the_time_constraint_class() {
        let promoted = serial_io_class();
        assert!(promoted.is_ok(), "{promoted:?}");

        #[repr(C)]
        struct MachTimebaseInfo {
            numer: u32,
            denom: u32,
        }

        unsafe extern "C" {
            fn mach_timebase_info(info: *mut MachTimebaseInfo) -> i32;
        }

        // SAFETY: the timebase output points to a live local.
        unsafe {
            let mut tb = MachTimebaseInfo { numer: 1, denom: 1 };
            assert_eq!(mach_timebase_info(&mut tb), 0, "mach_timebase_info");
            assert_ne!(tb.numer, 0);
            let (pol, get_default) = time_constraint();
            assert_eq!(
                get_default, 0,
                "policy is the thread's current setting, not the default"
            );
            assert_eq!(pol.period, mach_units(0.001, tb.numer, tb.denom), "period");
            assert_eq!(
                pol.computation,
                mach_units(0.0005, tb.numer, tb.denom),
                "computation"
            );
            assert_eq!(
                pol.constraint,
                mach_units(0.001, tb.numer, tb.denom),
                "constraint"
            );
            assert_eq!(pol.preemptible, 0);
        }
    }
}
