//! What a tick reports of the machine's own watchers (`TickOutput`): the words are the telemetry's, whatever the machine. A machine without a watcher
//! reports it idle.

use crate::AXES;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Blind {
    /// A whole clean window has not yet passed (arming, or after any of the causes below ended).
    Filling = 0,
    Gap = 1,
    Frozen = 2,
    Encoders = 3,
    Range = 4,
    /// No sample has arrived for over the alarm's gap limit.
    Silent = 5,
}

/// The status the telemetry carries (`code`) and the host names (`host/rtclient/protocol.py` `GYRO_STATES`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GyroState {
    /// Not driven: nothing is compared.
    Idle,
    Watching,
    Blind(Blind),
}

impl GyroState {
    pub fn code(self) -> u64 {
        match self {
            Self::Idle => 0,
            Self::Watching => 1,
            Self::Blind(b) => 2 + b as u64,
        }
    }
}

/// A blind the alarm has been in for the alarm's telling time (`GyroAlarm::last_blind`): why, since when (link time), and how long it had lasted when told.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BlindNote {
    pub cause: Blind,
    pub since_link_s: f64,
    pub blind_s: f64,
}

/// A tick on which the filter stood outside the tube (`Tube::observe`): where, and how far from the chain (mm, ball metric).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TubeExit {
    pub pose: [f64; AXES],
    pub dist: f64,
}
