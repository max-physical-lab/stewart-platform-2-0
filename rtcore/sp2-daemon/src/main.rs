//! The Stewart's `sp2-daemon`: the shared player built for the machine `RTCORE_MACHINE` names (.cargo/config.toml).

fn main() -> std::process::ExitCode {
    rtdaemon::cli::main()
}
