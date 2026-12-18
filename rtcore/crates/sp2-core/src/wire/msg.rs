//! Wire message vocabulary shared between PC and STM32 G474.
//! Matches `firmware/g474/core/fw_wire.h` and `host/base/linkvocab.py`.

use std::f64::consts::TAU;

use crate::LEGS;

use super::framing::{WireError, crc32};

pub const BUSES: usize = 2;
pub const NONE_US: i64 = i64::MIN;
pub const MAX_TEXT: usize = 200;
pub const AUX_TEXT: usize = 60;
pub const AUX_NEVER: u32 = 0xFFFF_FFFF;
pub const QOK_ALL: u8 = (1u8 << LEGS) - 1;
pub const NO_TURN: i16 = i16::MIN;
pub const MAX_TURNS: i16 = 40;
pub const GEAR_RATIO: f64 = 16.0;
pub const QREF_MAX: f64 = (MAX_TURNS as f64 + 1.0) * TAU / GEAR_RATIO;

pub const CURRENT_MIN: u16 = 100;
pub const CURRENT_MAX: u16 = 3000;
pub const CURRENT_DEFAULT: u16 = 3000;

pub const FAN_LEVEL_MAX: u16 = 1000;
pub const FAN_QUERY: u16 = 0xFFFF;
pub const LIGHT_LEVEL_MAX: u16 = 1000;
pub const LIGHT_QUERY: u16 = 0xFFFF;
pub const MPWR_OFF: u8 = 0;
pub const MPWR_ON: u8 = 1;
pub const MPWR_QUERY: u8 = 0xFF;

pub const ST_CLEARABLE: u8 = 0x01;
pub const ST_PINGS: u8 = 0x02;
pub const ST_BACK_SHIFT: u8 = 2;

pub const T_TARGET: u8 = 0x01;
pub const T_POWER: u8 = 0x02;
pub const T_CONFIG: u8 = 0x03;
pub const T_ORIGIN: u8 = 0x04;
pub const T_AUX: u8 = 0x05;
pub const T_FAN: u8 = 0x06;
pub const T_MPWR: u8 = 0x07;
pub const T_LIGHT: u8 = 0x08;
pub const T_MOTION: u8 = 0x09;
pub const T_STATUS: u8 = 0x81;
pub const T_REPLY: u8 = 0x82;
pub const T_HEALTH: u8 = 0x83;
pub const T_AUXLINE: u8 = 0x84;
pub const T_FANST: u8 = 0x85;
pub const T_MPWRST: u8 = 0x86;
pub const T_LIGHTST: u8 = 0x87;

pub const RESET_COUNT: u8 = 5;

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
    pub q: [f64; LEGS],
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
    pub addr: [u8; LEGS],
    pub sign: [i8; LEGS],
    pub turns: [i16; LEGS],
    pub current: [u16; LEGS],
    pub q_ref: Option<[Option<f32>; LEGS]>,
}

impl ConfigCmd {
    pub fn crc(&self) -> u32 {
        config_crc(&self.addr, &self.sign, &self.turns, &self.current)
    }
}

pub fn config_crc(
    addr: &[u8; LEGS],
    sign: &[i8; LEGS],
    turns: &[i16; LEGS],
    current: &[u16; LEGS],
) -> u32 {
    let mut buf = [0u8; 36];
    buf[0..6].copy_from_slice(addr);
    for (dst, &s) in buf[6..12].iter_mut().zip(sign) {
        *dst = s as u8;
    }
    for (i, &t) in turns.iter().enumerate() {
        let b = t.to_le_bytes();
        buf[12 + 2 * i] = b[0];
        buf[13 + 2 * i] = b[1];
    }
    for (i, &c) in current.iter().enumerate() {
        let b = c.to_le_bytes();
        buf[24 + 2 * i] = b[0];
        buf[25 + 2 * i] = b[1];
    }
    crc32(&buf)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OriginCmd {
    pub seq: u16,
    pub turns: [i16; LEGS],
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
    pub t: [f64; LEGS],
    pub q: [f64; LEGS],
    pub state: BoardState,
    pub drives: [DriveState; LEGS],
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
    pub asks: [u32; LEGS],
    pub misses: [u32; LEGS],
    pub skips: [u32; LEGS],
    pub slips: [u32; LEGS],
    pub giveups: [u32; LEGS],
    pub reset: Option<u8>,
    pub up_ms: Option<u32>,
    pub turns: Option<[i16; LEGS]>,
    pub turns_crc: Option<u32>,
    pub aux: Option<[u32; 7]>,
    pub fan: Option<FanState>,
    pub mpwr: Option<MpwrState>,
    /// Per-leg ambiguity delta in tenths of a degree (`None` if bit clear).
    pub ambiguous: Option<[Option<i16>; LEGS]>,
    pub down: Option<[u32; 4]>,
    pub quiet: Option<(u32, u8, u16)>,
    /// TARGET counts: late, rejected, slew-limited.
    pub tgt: Option<[u32; 3]>,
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
}
