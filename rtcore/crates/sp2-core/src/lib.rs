//! Pure deterministic control core for Stewart Platform 2.0.
//!
//! Zero OS I/O and zero heap allocation on the 800 Hz tick hot path.
//! Shared as the single source of truth by `sp2-daemon` (live/emu) and
//! `sp2-py` (Python simulation and offline evaluation).

pub mod clock;
pub mod engine;

/// The firmware's numbers this crate mirrors, generated from fw_cfg.h by build.rs (never typed).
pub mod fw_cfg {
    include!(concat!(env!("OUT_DIR"), "/fw_cfg_gen.rs"));
}
pub mod imu;
pub mod kin;
pub mod linkclock;
pub mod safety;
pub mod tag_grid;
pub mod wire;

/// Number of Stewart platform legs.
pub const LEGS: usize = 6;

/// Nominal host-to-G474 tick rate in Hz.
pub const HOST_HZ: f64 = 800.0;

/// Protocol version spoken between `sp2-daemon` and the Python hub.
pub const IPC_PROTOCOL_VERSION: u16 = 1;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn constants_match_platform_topology() {
        assert_eq!(LEGS, 6);
        assert_eq!(HOST_HZ, 800.0);
        assert_eq!(IPC_PROTOCOL_VERSION, 1);
    }
}
