//! Wire message vocabulary shared between PC and STM32 G474.
//! Follows `hwc/motor/wire.py`, the wire's one spec owner (`firmware/g474/core/fw_wire.h` is its C end).

use std::f64::consts::TAU;

use crate::AXES;

use super::framing::{WireError, crc32};

pub const BUSES: usize = crate::fw_cfg::BUSES;
pub const NONE_US: i64 = crate::fw_cfg::NONE_US;
pub const MAX_TEXT: usize = crate::fw_cfg::MAX_TEXT;
pub const AUX_TEXT: usize = crate::fw_cfg::AUX_TEXT;
pub const QOK_ALL: u8 = (1u8 << AXES) - 1;
pub const NO_TURN: i16 = crate::fw_cfg::NO_TURN;
pub const MAX_TURNS: i16 = crate::fw_cfg::MAX_TURNS;
/// The most a CONFIG's q_ref may be for axis `i` (crank rad): what `FW_MAX_TURNS` motor turns are at its gear.
pub const fn qref_max(i: usize) -> f64 {
    (MAX_TURNS as f64 + 1.0) * TAU / crate::fw_cfg::RATIO[i]
}

pub const CURRENT_DEFAULT: u16 = crate::fw_cfg::CURRENT_DEFAULT;

pub const FAN_LEVEL_MAX: u16 = crate::fw_cfg::FAN_LEVEL_MAX;
pub const FAN_QUERY: u16 = crate::fw_cfg::FAN_QUERY;
pub const LIGHT_LEVEL_MAX: u16 = crate::fw_cfg::LIGHT_LEVEL_MAX;
pub const LIGHT_QUERY: u16 = crate::fw_cfg::LIGHT_QUERY;
pub const MPWR_OFF: u8 = crate::fw_cfg::MPWR_OFF;
pub const MPWR_ON: u8 = crate::fw_cfg::MPWR_ON;
pub const MPWR_QUERY: u8 = crate::fw_cfg::MPWR_QUERY;

pub const ST_CLEARABLE: u8 = crate::fw_cfg::ST_CLEARABLE;
pub const ST_PINGS: u8 = crate::fw_cfg::ST_PINGS;
pub const ST_BACK_SHIFT: u8 = crate::fw_cfg::ST_BACK_SHIFT;

pub const T_TARGET: u8 = crate::fw_cfg::T_TARGET;
pub const T_POWER: u8 = crate::fw_cfg::T_POWER;
pub const T_CONFIG: u8 = crate::fw_cfg::T_CONFIG;
pub const T_ORIGIN: u8 = crate::fw_cfg::T_ORIGIN;
pub const T_AUX: u8 = crate::fw_cfg::T_AUX;
pub const T_FAN: u8 = crate::fw_cfg::T_FAN;
pub const T_MPWR: u8 = crate::fw_cfg::T_MPWR;
pub const T_LIGHT: u8 = crate::fw_cfg::T_LIGHT;
pub const T_MOTION: u8 = crate::fw_cfg::T_MOTION;
pub const T_STATUS: u8 = crate::fw_cfg::T_STATUS;
pub const T_REPLY: u8 = crate::fw_cfg::T_REPLY;
pub const T_HEALTH: u8 = crate::fw_cfg::T_HEALTH;
pub const T_AUXLINE: u8 = crate::fw_cfg::T_AUXLINE;
pub const T_FANST: u8 = crate::fw_cfg::T_FANST;
pub const T_MPWRST: u8 = crate::fw_cfg::T_MPWRST;
pub const T_LIGHTST: u8 = crate::fw_cfg::T_LIGHTST;
pub const T_FDIAG: u8 = crate::fw_cfg::T_FDIAG;

pub const RESET_COUNT: u8 = crate::fw_cfg::RESET_COUNT;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum BoardState {
    Booting = 0,
    Off = 1,
    Enabling = 2,
    On = 3,
    Stopped = 4,
    Fault = 5,
    Clearing = 6,
}

impl BoardState {
    pub fn from_code(code: u8) -> Result<Self, WireError> {
        match code {
            0 => Ok(Self::Booting),
            1 => Ok(Self::Off),
            2 => Ok(Self::Enabling),
            3 => Ok(Self::On),
            4 => Ok(Self::Stopped),
            5 => Ok(Self::Fault),
            6 => Ok(Self::Clearing),
            _ => Err(WireError::new(format!("unknown board state {code}"))),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Booting => "booting",
            Self::Off => "off",
            Self::Enabling => "enabling",
            Self::On => "on",
            Self::Stopped => "stopped",
            Self::Fault => "fault",
            Self::Clearing => "clearing",
        }
    }

    pub fn parse(s: &str) -> Result<Self, WireError> {
        match s {
            "booting" => Ok(Self::Booting),
            "off" => Ok(Self::Off),
            "enabling" => Ok(Self::Enabling),
            "on" => Ok(Self::On),
            "stopped" => Ok(Self::Stopped),
            "fault" => Ok(Self::Fault),
            "clearing" => Ok(Self::Clearing),
            _ => Err(WireError::new(format!("unknown board state {s:?}"))),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum DriveState {
    On = 0,
    Off = 1,
    Tripped = 2,
    Clearing = 3,
}

impl DriveState {
    pub fn from_code(code: u8) -> Result<Self, WireError> {
        match code {
            0 => Ok(Self::On),
            1 => Ok(Self::Off),
            2 => Ok(Self::Tripped),
            3 => Ok(Self::Clearing),
            _ => Err(WireError::new(format!("unknown drive state {code}"))),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::On => "on",
            Self::Off => "off",
            Self::Tripped => "tripped",
            Self::Clearing => "clearing",
        }
    }

    pub fn parse(s: &str) -> Result<Self, WireError> {
        match s {
            "on" => Ok(Self::On),
            "off" => Ok(Self::Off),
            "tripped" => Ok(Self::Tripped),
            "clearing" => Ok(Self::Clearing),
            _ => Err(WireError::new(format!("unknown drive state {s:?}"))),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum PowerAction {
    Enable = 1,
    Release = 2,
    Stop = 3,
    Clear = 4,
    Reboot = 5,
    Inject = 6,
}

impl PowerAction {
    pub fn from_code(code: u8) -> Result<Self, WireError> {
        match code {
            1 => Ok(Self::Enable),
            2 => Ok(Self::Release),
            3 => Ok(Self::Stop),
            4 => Ok(Self::Clear),
            5 => Ok(Self::Reboot),
            6 => Ok(Self::Inject),
            _ => Err(WireError::new(format!("power action code {code}"))),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Enable => "enable",
            Self::Release => "release",
            Self::Stop => "stop",
            Self::Clear => "clear",
            Self::Reboot => "reboot",
            Self::Inject => "inject",
        }
    }

    pub fn parse(s: &str) -> Result<Self, WireError> {
        match s {
            "enable" => Ok(Self::Enable),
            "release" => Ok(Self::Release),
            "stop" => Ok(Self::Stop),
            "clear" => Ok(Self::Clear),
            "reboot" => Ok(Self::Reboot),
            "inject" => Ok(Self::Inject),
            _ => Err(WireError::new(format!("unknown power action {s:?}"))),
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Target {
    pub tag_s: f64,
    pub q: [f64; AXES],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PowerCmd {
    pub seq: u16,
    pub action: PowerAction,
    pub leg: Option<u8>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ConfigCmd {
    pub seq: u16,
    pub addr: [u8; AXES],
    pub sign: [i8; AXES],
    pub turns: [i16; AXES],
    pub current: [u16; AXES],
    pub q_ref: Option<[Option<f32>; AXES]>,
}

impl ConfigCmd {
    pub fn crc(&self) -> u32 {
        config_crc(&self.addr, &self.sign, &self.turns, &self.current)
    }
}

pub fn config_crc(
    addr: &[u8; AXES],
    sign: &[i8; AXES],
    turns: &[i16; AXES],
    current: &[u16; AXES],
) -> u32 {
    // `<{N}B{N}b{N}h{N}H`
    let mut buf = [0u8; 6 * AXES];
    buf[..AXES].copy_from_slice(addr);
    for (dst, &s) in buf[AXES..2 * AXES].iter_mut().zip(sign) {
        *dst = s as u8;
    }
    for (i, &t) in turns.iter().enumerate() {
        let b = t.to_le_bytes();
        buf[2 * AXES + 2 * i] = b[0];
        buf[2 * AXES + 2 * i + 1] = b[1];
    }
    for (i, &c) in current.iter().enumerate() {
        let b = c.to_le_bytes();
        buf[4 * AXES + 2 * i] = b[0];
        buf[4 * AXES + 2 * i + 1] = b[1];
    }
    crc32(&buf)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OriginCmd {
    pub seq: u16,
    pub turns: [i16; AXES],
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AuxCmd {
    pub seq: u16,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AuxLine {
    pub seq: u16,
    pub text: String,
}

pub fn aux_body_ok(text: &str) -> bool {
    let bytes = text.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= AUX_TEXT
        && bytes
            .iter()
            .all(|&b| (b' '..=b'~').contains(&b) && b != b'$' && b != b'*')
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FanCmd {
    pub seq: u16,
    pub level: u16,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FanState {
    pub seq: u16,
    pub level: u16,
    pub pm: u16,
    pub duty: u16,
    pub kick: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LightCmd {
    pub seq: u16,
    pub level: u16,
}

/// MOTION (SC3, #1199): the host's explicit request for a new motion. It ends the G474's host-silence hold `epoch` names (HEALTH quiet's
/// count) and nothing else; answered by a REPLY.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MotionCmd {
    pub seq: u16,
    pub epoch: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LightState {
    pub seq: u16,
    pub level: u16,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MpwrCmd {
    pub seq: u16,
    pub level: u8,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MpwrState {
    pub seq: u16,
    pub on: bool,
    pub ms: u32,
    pub dwell_ms: u16,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Status {
    pub t: [f64; AXES],
    pub q: [f64; AXES],
    pub state: BoardState,
    pub drives: [DriveState; AXES],
    pub fault: Option<String>,
    pub clearable: bool,
    pub now: f64,
    pub off: f64,
    /// `None` when firmware lacks drive heartbeat; `Some(mask)` where bit `i` means leg `i` is back.
    pub back_mask: Option<u8>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct StatusMsg {
    pub seq: u16,
    pub status: Status,
    pub fw: u32,
    pub cfg: u32,
    pub tgt: u16,
    pub ack: u16,
    pub qok: u8,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Reply {
    pub seq: u16,
    pub ok: bool,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct HealthMsg {
    pub seq: u16,
    pub f5_deferred: u32,
    pub f5_clipped: u32,
    pub stray: u32,
    pub bad_crc: u32,
    pub tx_refused: u32,
    pub tec: [u8; BUSES],
    pub rec: [u8; BUSES],
    pub asks: [u32; AXES],
    pub misses: [u32; AXES],
    pub skips: [u32; AXES],
    pub slips: [u32; AXES],
    pub giveups: [u32; AXES],
    pub reset: Option<u8>,
    pub up_ms: Option<u32>,
    pub turns: Option<[i16; AXES]>,
    pub turns_crc: Option<u32>,
    pub aux: Option<[u32; 7]>,
    pub fan: Option<FanState>,
    pub mpwr: Option<MpwrState>,
    /// Per-leg ambiguity delta in tenths of a degree (`None` if bit clear).
    pub ambiguous: Option<[Option<i16>; AXES]>,
    pub down: Option<[u32; 4]>,
    pub quiet: Option<(u32, u8, u16)>,
    /// TARGET counts: late, rejected, slew-limited.
    pub tgt: Option<[u32; 3]>,
}

/// One register of a `FollowDiag`: `asked` NaN = never sent, only `answered` NaN = no answer by the diagnosis' end; `data` is what the drive
/// sent between the reply's code and its CRC.
#[derive(Debug, Clone, PartialEq)]
pub struct DiagRead {
    pub code: u8,
    pub asked: f64,
    pub answered: f64,
    pub data: Vec<u8>,
}

/// FDIAG (#1866): what the G474 read of the drive that stopped following F5 (`hwc/motor/linkvocab.py` FollowDiag has the fields). `end` and
/// `hold` stay codes: the host names them, and a code only a newer board has is still carried.
#[derive(Debug, Clone, PartialEq)]
pub struct FollowDiag {
    pub n: u16,
    pub leg: u8,
    pub end: u8,
    pub hold: u8,
    pub t: f64,
    pub done: f64,
    pub command: f64,
    pub read: f64,
    pub origin: f64,
    pub reads: Vec<DiagRead>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum WireMsg {
    Target(Target),
    Power(PowerCmd),
    Config(ConfigCmd),
    Origin(OriginCmd),
    Aux(AuxCmd),
    Fan(FanCmd),
    Light(LightCmd),
    Motion(MotionCmd),
    Mpwr(MpwrCmd),
    Status(StatusMsg),
    Reply(Reply),
    Health(Box<HealthMsg>),
    AuxLine(AuxLine),
    FanState(FanState),
    LightState(LightState),
    MpwrState(MpwrState),
    FollowDiag(Box<FollowDiag>),
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;
    use crate::wire::{Decoder, WireMsg};

    fn unhex(s: &str) -> Vec<u8> {
        (0..s.len())
            .step_by(2)
            .map(|i| {
                let v = u8::from_str_radix(&s[i..i + 2], 16);
                assert!(v.is_ok(), "fixture hex");
                v.unwrap_or(0)
            })
            .collect()
    }

    /// The CONFIG golden of tests/fixtures/wire_frames.json (the Python codec and the C firmware
    /// test against the same file): the frame decodes field by field, and its crc32 (over the
    /// 36-byte pack, 6B 6b 6h 6H) is the fixture's.
    #[test]
    fn config_crc_matches_the_golden_frame() {
        let addr = [3, 1, 2, 4, 5, 6];
        let sign = [1, -1, 1, -1, 1, -1];
        let turns = [0, -3, 5, 0, 1, 40];
        let current = [3000, 1000, 100, 2500, 1500, 3000];
        assert_eq!(config_crc(&addr, &sign, &turns, &current), 1_597_283_065);
        let golden = unhex(
            "0303090d03010204050601ff01ff01ff0104fdff0501010201022806b80be8036409c409dc05b80bd99300",
        );
        let mut dec = Decoder::new();
        let msgs = dec.feed(&golden);
        assert_eq!(msgs.len(), 1, "one CONFIG frame: {msgs:?}");
        assert!(
            matches!(&msgs[0], WireMsg::Config(_)),
            "not a CONFIG: {:?}",
            msgs[0]
        );
        let WireMsg::Config(cmd) = &msgs[0] else {
            return;
        };
        assert_eq!(cmd.seq, 9);
        assert_eq!(cmd.addr, addr);
        assert_eq!(cmd.sign, sign);
        assert_eq!(cmd.turns, turns);
        assert_eq!(cmd.current, current);
        assert_eq!(cmd.q_ref, None);
        assert_eq!(cmd.crc(), 1_597_283_065);
        assert_eq!(dec.frames, 1);
        assert_eq!(dec.bad, 0);
    }
}
