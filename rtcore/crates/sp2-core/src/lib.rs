//! Pure deterministic control core for Stewart Platform 2.0.
//!
//! Zero OS I/O and zero heap allocation on the 800 Hz tick hot path.
//! Shared as the single source of truth by `sp2-daemon` (live/emu).

pub mod clock;
pub mod engine;

/// The firmware's numbers this crate mirrors, generated from the firmware headers by build.rs (never typed).
pub mod fw_cfg {
    include!(concat!(env!("OUT_DIR"), "/fw_cfg_gen.rs"));
}
pub mod imu;
pub mod linkclock;
pub mod machine;
pub mod safety;
pub mod tag_grid;
pub mod wire;

/// Drives the machine has: the length of every per-axis array (`FW_N`).
pub const AXES: usize = fw_cfg::AXES;

/// Every axis at zero.
pub const ZERO_POSE: [f64; AXES] = [0.0; AXES];

/// Nominal host-to-G474 tick rate in Hz.
pub const HOST_HZ: f64 = 800.0;

/// Protocol version spoken between `sp2-daemon` and the Python hub.
pub const IPC_PROTOCOL_VERSION: u16 = 1;

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn constants_match_platform_topology() {
        assert_eq!(HOST_HZ, 800.0);
        assert_eq!(IPC_PROTOCOL_VERSION, 1);
    }
}
