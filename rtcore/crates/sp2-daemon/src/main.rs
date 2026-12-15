//! Standalone hard-real-time control daemon for Stewart Platform 2.0.
//!
//! Three-thread architecture:
//! - `rt-tick`: 800 Hz lock-free, allocation-free control tick and state machine
//! - `serial-io`: G474 USB CDC / emulator pty COBS+CRC framing and supervision
//! - `ipc-bridge`: local Unix domain socket bridge to the Python hub

use std::env;
use std::process::ExitCode;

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
    eprintln!("sp2-daemon: not yet wired to a serial transport (Phase 0 skeleton); pass --version");
    ExitCode::from(2)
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
