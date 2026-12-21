//! CLI entry point for `sp2-daemon`.

// A bare `eprint!`/`eprintln!` panics when stderr is gone (EPIPE once the hub that read it died), and the thread it kills may be the one
// ending the daemon: every diagnostic goes through `sp2_daemon::diag::warn` (#1356, #1393, #1523).
#![deny(clippy::print_stderr)]
// The same for stdout (#1524): the hub's stdout is the daemon's (host/rtclient/conn.py), so a `print!`/`println!` at run time panics
// the same way once that pipe has no reader.
#![deny(clippy::print_stdout)]

use std::env;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use sp2_core::wire::CURRENT_DEFAULT;
use sp2_daemon::diag::warn;
use sp2_daemon::rig::{DaemonConfigFile, load_rig};
use sp2_daemon::serial_io::{LINK_TIMEOUT_S, SerialConfig};
use sp2_daemon::{DaemonOptions, run_daemon};

static SHUTDOWN_SIGNAL: AtomicBool = AtomicBool::new(false);

extern "C" fn handle_signal(_sig: libc::c_int) {
    SHUTDOWN_SIGNAL.store(true, Ordering::Release);
}

/// Whether the process that started this daemon is gone (#1393): the daemon was reparented, so `getppid()` no longer names the owner it
/// started under. macOS has no PDEATHSIG, so the sig-watch thread asks every 20 ms. A daemon started by pid 1 (launchd, init) keeps pid 1
/// as its parent, so it never trips: being parented by pid 1 is not itself the sign (a mutant that read it so is red on the test below).
/// Known gap: an owner that dies before the daemon's first `getppid()` leaves `owner` reading the reaper (pid 1, or a subreaper), so
/// that daemon never trips either; it still ends on SIGTERM, and the window is the few µs between exec and that call.
fn owner_gone(owner: libc::pid_t, now: libc::pid_t) -> bool {
    now != owner
}

fn install_signals() {
    // SAFETY: `sigaction` with a handler writing only a lock-free AtomicBool.
    unsafe {
        let mut sa: libc::sigaction = std::mem::zeroed();
        sa.sa_sigaction = handle_signal as *const () as usize;
        libc::sigemptyset(&mut sa.sa_mask);
        sa.sa_flags = 0;
        libc::sigaction(libc::SIGINT, &sa, std::ptr::null_mut());
        libc::sigaction(libc::SIGTERM, &sa, std::ptr::null_mut());
    }
}

fn parse_pos_finite(name: &str, raw: &str) -> Result<f64, String> {
    let v = raw
        .parse::<f64>()
        .map_err(|_| format!("invalid {name} {raw:?}"))?;
    if !v.is_finite() || v <= 0.0 {
        return Err(format!("{name} must be finite > 0, got {v}"));
    }
    Ok(v)
}

/// `--version`'s line: the one print to stdout, allowed because it is a process of its own, asked by a person or a build before any hub reads
/// the daemon (#1524).
#[allow(clippy::print_stdout)]
fn print_version() {
    println!(
        "sp2-daemon {} (ipc v{}, {} legs @ {:.0} Hz)",
        env!("CARGO_PKG_VERSION"),
        sp2_core::IPC_PROTOCOL_VERSION,
        sp2_core::LEGS,
        sp2_core::HOST_HZ,
    );
}

fn run(args: &[String]) -> ExitCode {
    if args.iter().any(|a| a == "--version" || a == "-V") {
        print_version();
        return ExitCode::SUCCESS;
    }

    let mut sock: Option<PathBuf> = None;
    let mut serial: Option<String> = None;
    let mut rig_path: Option<PathBuf> = None;
    let mut cfg_path: Option<PathBuf> = None;
    let mut rate_hz = sp2_core::HOST_HZ;
    let mut link_timeout_s = LINK_TIMEOUT_S;
    let mut clock: Option<PathBuf> = None;
    let mut raw_base: Option<PathBuf> = None;

    let mut i = 0;
    while i < args.len() {
        let key = args[i].as_str();
        let next = args.get(i + 1);
        match (key, next) {
            ("--sock", Some(v)) => {
                sock = Some(PathBuf::from(v));
                i += 2;
            }
            ("--serial", Some(v)) => {
                serial = Some(v.clone());
                i += 2;
            }
            ("--rig", Some(v)) => {
                rig_path = Some(PathBuf::from(v));
                i += 2;
            }
            ("--config", Some(v)) => {
                cfg_path = Some(PathBuf::from(v));
                i += 2;
            }
            ("--clock", Some(v)) => {
                clock = Some(PathBuf::from(v));
                i += 2;
            }
            ("--raw-base", Some(v)) => {
                raw_base = Some(PathBuf::from(v));
                i += 2;
            }
            ("--rate", Some(v)) => match parse_pos_finite("--rate", v) {
                Ok(r) => {
                    rate_hz = r;
                    i += 2;
                }
                Err(e) => {
                    warn(&format!("sp2-daemon: {e}"));
                    return ExitCode::from(2);
                }
            },
            ("--link-timeout", Some(v)) => match parse_pos_finite("--link-timeout", v) {
                Ok(t) => {
                    link_timeout_s = t;
                    i += 2;
                }
                Err(e) => {
                    warn(&format!("sp2-daemon: {e}"));
                    return ExitCode::from(2);
                }
            },
            _ => {
                warn(&format!(
                    "sp2-daemon: unknown or incomplete argument {key:?}"
                ));
                return ExitCode::from(2);
            }
        }
    }

    let (Some(sock_path), Some(device), Some(rig_file)) = (sock, serial, rig_path) else {
        warn(
            "usage: sp2-daemon --sock PATH --serial DEV --rig RIG.JSON [--config CFG.JSON] [--rate 800] [--clock SHARED_CLOCK_FILE] [--raw-base LOG.raw]",
        );
        return ExitCode::from(2);
    };

    let ik = match load_rig(&rig_file) {
        Ok(ik) => ik,
        Err(e) => {
            warn(&format!("sp2-daemon: {e}"));
            return ExitCode::from(1);
        }
    };

    let cfg_file = match cfg_path {
        Some(p) => match DaemonConfigFile::load(&p) {
            Ok(c) => Some(c),
            Err(e) => {
                warn(&format!("sp2-daemon: {e}"));
                return ExitCode::from(1);
            }
        },
        None => None,
    };

    install_signals();
    // SAFETY: getppid takes nothing and cannot fail.
    let owner = unsafe { libc::getppid() };
    let shutdown = Arc::new(AtomicBool::new(false));
    let sh_watch = Arc::clone(&shutdown);
    let sig_poller = std::thread::Builder::new()
        .name("sig-watch".to_string())
        .spawn(move || {
            while !sh_watch.load(Ordering::Relaxed) {
                // The owner's death is a SIGTERM: the same flag, so the same shutdown (the brake-and-hold stop, then the port let go). A
                // daemon outliving its owner held the serial port (flock + TIOCEXCL) from the owner's successor, and a test's stdout (#1393).
                // SAFETY: as above.
                let now = unsafe { libc::getppid() };
                let lost = owner_gone(owner, now) && !SHUTDOWN_SIGNAL.swap(true, Ordering::AcqRel);
                if SHUTDOWN_SIGNAL.load(Ordering::Acquire) {
                    // the shutdown first, the line after: a stderr that blocks (full, its reader alive) must not hold it back
                    sh_watch.store(true, Ordering::Release);
                    if lost {
                        warn(&format!("sp2-daemon: its owner (pid {owner}) is gone (parent now pid {now}): shutting down as on SIGTERM"));
                    }
                    break;
                }
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
        });
    // Without the watch a daemon outlives its owner holding the serial port: refuse to run rather than run unwatched.
    let sig_poller = match sig_poller {
        Ok(h) => h,
        Err(e) => {
            warn(&format!(
                "sp2-daemon: cannot start the owner-death watch: {e}"
            ));
            return ExitCode::from(1);
        }
    };

    let (serial_cfg, lash, rise, rebase) = match cfg_file {
        Some(c) => {
            let lash = c.build_lash(&ik);
            let serial_cfg = c.into_serial(device, link_timeout_s);
            (
                serial_cfg,
                lash,
                c.rise.unwrap_or(200e-6),
                c.rebase.unwrap_or(1.0),
            )
        }
        None => (
            SerialConfig {
                device,
                expected_fw: None,
                addr: [1, 2, 3, 4, 5, 6],
                sign: [1, 1, 1, 1, 1, 1],
                turns: [0; 6],
                current: [CURRENT_DEFAULT; 6],
                q_ref: None,
                adoptable: Vec::new(),
                link_timeout_s,
            },
            None,
            200e-6,
            1.0,
        ),
    };

    let opts = DaemonOptions {
        sock_path,
        serial: serial_cfg,
        ik,
        lash,
        rate_hz,
        rise,
        rebase,
        clock,
        raw_base,
        raw_segment_bytes: sp2_daemon::rawlog::SEGMENT_BYTES,
    };

    let res = run_daemon(opts, Arc::clone(&shutdown));
    shutdown.store(true, Ordering::Release);
    let _ = sig_poller.join();
    match res {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            warn(&format!("sp2-daemon fatal: {e}"));
            ExitCode::from(75)
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    run(&args)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_daemon_whose_parent_changed_has_lost_its_owner() {
        assert!(owner_gone(4242, 1));
        assert!(owner_gone(4242, 777)); // (reparented to a subreaper, not pid 1)
        assert!(!owner_gone(4242, 4242));
    }

    #[test]
    fn a_daemon_started_by_pid_1_never_loses_its_owner() {
        // a launchd- or init-owned daemon: its parent stays pid 1, and nothing it sees may read as the owner's death
        assert!(!owner_gone(1, 1));
    }

    #[test]
    fn version_flag_succeeds() {
        assert_eq!(run(&["--version".to_string()]), ExitCode::SUCCESS);
    }

    #[test]
    fn missing_args_exits_usage() {
        assert_eq!(run(&[]), ExitCode::from(2));
    }

    #[test]
    fn non_finite_or_non_positive_rate_and_timeout_rejected() {
        assert_eq!(
            run(&["--rate".to_string(), "NaN".to_string()]),
            ExitCode::from(2)
        );
        assert_eq!(
            run(&["--link-timeout".to_string(), "inf".to_string()]),
            ExitCode::from(2)
        );
        assert_eq!(
            run(&["--link-timeout".to_string(), "0".to_string()]),
            ExitCode::from(2)
        );
    }
}
