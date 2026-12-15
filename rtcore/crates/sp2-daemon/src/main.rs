//! CLI entry point for `sp2-daemon`.

use std::env;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use sp2_core::wire::CURRENT_DEFAULT;
use sp2_daemon::rig::{DaemonConfigFile, load_rig};
use sp2_daemon::serial_io::{LINK_TIMEOUT_S, SerialConfig};
use sp2_daemon::{DaemonOptions, run_daemon};

static SHUTDOWN_SIGNAL: AtomicBool = AtomicBool::new(false);

extern "C" fn handle_signal(_sig: libc::c_int) {
    SHUTDOWN_SIGNAL.store(true, Ordering::Release);
}

fn install_signals() {
    // SAFETY: signal handler writes only a lock-free AtomicBool.
    unsafe {
        libc::signal(
            libc::SIGINT,
            handle_signal as *const () as libc::sighandler_t,
        );
        libc::signal(
            libc::SIGTERM,
            handle_signal as *const () as libc::sighandler_t,
        );
    }
}

fn run(args: &[String]) -> ExitCode {
    if args.iter().any(|a| a == "--version" || a == "-V") {
        println!(
            "sp2-daemon {} (ipc v{}, {} legs @ {:.0} Hz)",
            env!("CARGO_PKG_VERSION"),
            sp2_core::IPC_PROTOCOL_VERSION,
            sp2_core::LEGS,
            sp2_core::HOST_HZ,
        );
        return ExitCode::SUCCESS;
    }

    let mut sock: Option<PathBuf> = None;
    let mut serial: Option<String> = None;
    let mut rig_path: Option<PathBuf> = None;
    let mut cfg_path: Option<PathBuf> = None;
    let mut rate_hz = sp2_core::HOST_HZ;
    let mut link_timeout_s = LINK_TIMEOUT_S;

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
            ("--rate", Some(v)) => {
                let Ok(r) = v.parse::<f64>() else {
                    eprintln!("sp2-daemon: invalid --rate {v:?}");
                    return ExitCode::from(2);
                };
                rate_hz = r;
                i += 2;
            }
            ("--link-timeout", Some(v)) => {
                let Ok(t) = v.parse::<f64>() else {
                    eprintln!("sp2-daemon: invalid --link-timeout {v:?}");
                    return ExitCode::from(2);
                };
                link_timeout_s = t;
                i += 2;
            }
            _ => {
                eprintln!("sp2-daemon: unknown or incomplete argument {key:?}");
                return ExitCode::from(2);
            }
        }
    }

    let (Some(sock_path), Some(device), Some(rig_file)) = (sock, serial, rig_path) else {
        eprintln!(
            "usage: sp2-daemon --sock PATH --serial DEV --rig RIG.JSON [--config CFG.JSON] [--rate 800]"
        );
        return ExitCode::from(2);
    };

    let ik = match load_rig(&rig_file) {
        Ok(ik) => ik,
        Err(e) => {
            eprintln!("sp2-daemon: {e}");
            return ExitCode::from(1);
        }
    };

    let cfg_file = match cfg_path {
        Some(p) => match DaemonConfigFile::load(&p) {
            Ok(c) => Some(c),
            Err(e) => {
                eprintln!("sp2-daemon: {e}");
                return ExitCode::from(1);
            }
        },
        None => None,
    };

    install_signals();
    let shutdown = Arc::new(AtomicBool::new(false));
    let sh_watch = Arc::clone(&shutdown);
    let _sig_poller = std::thread::Builder::new()
        .name("sig-watch".to_string())
        .spawn(move || {
            while !sh_watch.load(Ordering::Relaxed) {
                if SHUTDOWN_SIGNAL.load(Ordering::Acquire) {
                    sh_watch.store(true, Ordering::Release);
                    break;
                }
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
        });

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
    };

    match run_daemon(opts, shutdown) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("sp2-daemon fatal: {e}");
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
    fn version_flag_succeeds() {
        assert_eq!(run(&["--version".to_string()]), ExitCode::SUCCESS);
    }

    #[test]
    fn missing_args_exits_usage() {
        assert_eq!(run(&[]), ExitCode::from(2));
    }
}
