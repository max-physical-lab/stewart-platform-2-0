//! OS-level real-time thread scheduling and monotonic clock helpers.
//!
//! macOS: promotes ONLY `rt-tick` to `QOS_CLASS_USER_INTERACTIVE` +
//! `THREAD_TIME_CONSTRAINT_POLICY` (matching `host/served/realrun.py`).
//! Linux: best-effort `SCHED_FIFO` + `mlockall`.

use std::time::Instant;

/// Monotonic seconds elapsed since `origin`.
#[inline]
pub fn elapsed_s(origin: Instant) -> f64 {
    origin.elapsed().as_secs_f64()
}

/// Promote the calling thread (`rt-tick` only) to real-time priority.
/// Returns `Ok(())` on success or a diagnostic message on non-fatal failure.
pub fn promote_rt_tick(rate_hz: f64) -> Result<(), String> {
    let period_s = 1.0 / rate_hz.max(1.0);
    promote_platform(period_s, 0.5 * period_s, period_s)
}

#[cfg(target_os = "macos")]
fn promote_platform(period_s: f64, computation_s: f64, constraint_s: f64) -> Result<(), String> {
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

    const QOS_CLASS_USER_INTERACTIVE: u32 = 0x21;
    const THREAD_TIME_CONSTRAINT_POLICY: u32 = 2;

    unsafe extern "C" {
        fn pthread_set_qos_class_self_np(qos_class: u32, relative_priority: i32) -> i32;
        fn mach_timebase_info(info: *mut MachTimebaseInfo) -> i32;
        fn pthread_mach_thread_np(thread: libc::pthread_t) -> u32;
        fn thread_policy_set(
            thread: u32,
            flavor: u32,
            policy_info: *const ThreadTimeConstraintPolicy,
            count: u32,
        ) -> i32;
    }

    // SAFETY: POSIX/Mach thread-self calls with valid stack pointers.
    // `pthread_mach_thread_np` borrows the thread port without incrementing send rights.
    unsafe {
        let rc = pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
        if rc != 0 {
            return Err(format!("pthread_set_qos_class_self_np failed ({rc})"));
        }
        let mut tb = MachTimebaseInfo { numer: 1, denom: 1 };
        let rc_tb = mach_timebase_info(&mut tb);
        if rc_tb != 0 || tb.numer == 0 {
            return Err(format!("mach_timebase_info failed ({rc_tb})"));
        }
        let per_s = f64::from(tb.denom) / f64::from(tb.numer) * 1e9;
        let pol = ThreadTimeConstraintPolicy {
            period: (period_s * per_s) as u32,
            computation: (computation_s * per_s) as u32,
            constraint: (constraint_s * per_s) as u32,
            preemptible: 0,
        };
        let mach_tid = pthread_mach_thread_np(libc::pthread_self());
        let kr = thread_policy_set(mach_tid, THREAD_TIME_CONSTRAINT_POLICY, &pol, 4);
        if kr != 0 {
            return Err(format!("thread_policy_set(time_constraint) failed ({kr})"));
        }
    }
    Ok(())
}

#[cfg(target_os = "linux")]
fn promote_platform(_period_s: f64, _computation_s: f64, _constraint_s: f64) -> Result<(), String> {
    let mut warnings: Vec<String> = Vec::new();
    // SAFETY: best-effort mlockall + SCHED_FIFO on calling thread.
    unsafe {
        if libc::mlockall(libc::MCL_CURRENT | libc::MCL_FUTURE) != 0 {
            warnings.push(format!(
                "mlockall failed ({})",
                std::io::Error::last_os_error()
            ));
        }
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
            warnings.push(format!("pthread_setschedparam(SCHED_FIFO) failed ({rc})"));
        }
    }
    if warnings.is_empty() {
        Ok(())
    } else {
        Err(warnings.join("; "))
    }
}

#[cfg(not(any(target_os = "macos", target_os = "linux")))]
fn promote_platform(_period_s: f64, _computation_s: f64, _constraint_s: f64) -> Result<(), String> {
    Ok(())
}
