//! Single explicit machine state machine, encoder reading tracker, and
//! fixed-capacity setpoint history (zero heap allocation on the hot path).

use super::gyro::{BlindNote, GyroState};
use super::tube::TubeExit;
use crate::LEGS;
use crate::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, ZERO_POSE};
use crate::safety::GuardTrip;
use crate::wire::{BoardState, DriveState, QOK_ALL};

use super::modes::ModeKind;

pub const FAR_S: f64 = 0.25;
pub const FK_SEEDS: [[f64; LEGS]; 4] = [
    [0.0, 0.0, 40.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 80.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 120.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 138.0, 0.0, 0.0, 0.0],
];

/// Multi-seed forward kinematics fallback (matches `host/session/host.py` + `rigdata.py` FK_SEEDS).
pub fn solve_fk_seeded(
    ik: &CrankIK,
    t: f64,
    q: &[f64; LEGS],
    fk_guess: &mut [f64; LEGS],
    far_t: &mut f64,
) -> Option<[f64; LEGS]> {
    if !q.iter().all(|v| v.is_finite()) {
        return None;
    }
    if let Ok(p) = ik.forward(q, fk_guess, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) {
        *fk_guess = p;
        return Some(p);
    }
    if let Ok(p) = ik.forward(q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) {
        *fk_guess = p;
        return Some(p);
    }
    if t - *far_t >= FAR_S {
        *far_t = t;
        for seed in &FK_SEEDS {
            if let Ok(p) = ik.forward(q, seed, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) {
                *fk_guess = p;
                return Some(p);
            }
        }
    }
    None
}

/// Maximum extrapolation horizon for encoder reads (matches `host/session/host.py AGE_MAX`).
pub const AGE_MAX_S: f64 = 0.1;

/// Host silence after which the G474 holds (`FW_USB_QUIET`, firmware/g474/core/fw_cfg.h, generated
/// by build.rs). A gap of at least this much on the loop clock
/// (`TickInput::t`: seconds since the daemon origin) is a host stall (`ControlEngine::observe_clock`).
pub const FW_USB_QUIET_S: f64 = crate::fw_cfg::USB_QUIET;

/// Fixed ring-buffer length for setpoint history (512 ticks = 0.64 s at 800 Hz).
pub const HISTORY_LEN: usize = 512;

/// Why the engine abandoned the motion in hand (`ControlEngine::invalidate_motion`, #1525). The daemon tells the host, so the host's move
/// ends `dropped` with this reason instead of running out its time and reading `short`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Abandon {
    /// The link went down, or the G474 held after a host silence (SC3, #1199), while the motion was in hand.
    LinkInterrupted,
    /// A host stall: `FW_USB_QUIET_S` or more of link time since the last tick (`ControlEngine::observe_clock`).
    HostStall,
    /// The link clock could not be read on a tick (the emulator's clock file, #1371).
    LinkClockUnreadable,
    RecoveryEvidenceExpired,
}

impl core::fmt::Display for Abandon {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(match self {
            Self::LinkInterrupted => "the link went down or the G474 held after a host silence",
            Self::HostStall => {
                "a host stall: the loop's link time jumped by the G474's silence limit or more"
            }
            Self::LinkClockUnreadable => "the link clock could not be read",
            Self::RecoveryEvidenceExpired => "the camera's authorization for recovery expired",
        })
    }
}

/// A motion the engine abandoned (`ControlEngine::invalidate_motion`, #1525): why, the mode it ended, and the id of the trajectory it
/// dropped (the id the host loaded it under), so the host ends that trajectory's move and no later one.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Abandoned {
    pub cause: Abandon,
    pub mode: ModeKind,
    /// `Some` when `mode` is `Trajectory`; a stream has no id.
    pub traj_id: Option<u64>,
}

/// Single authoritative machine state (replaces scattered flags across Host/Runner/Live).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum MachineState {
    Disconnected = 0,
    Handshaking = 1,
    WaitingPower = 2,
    Off = 3,
    Enabling = 4,
    On = 5,
    Stopped = 6,
    Fault = 7,
}

impl MachineState {
    pub fn allows_motion_command(self) -> bool {
        matches!(self, Self::On)
    }

    /// Derive authoritative state from link connectivity and latest board snapshot.
    pub fn from_board(
        link_up: bool,
        board: Option<BoardState>,
        qok: u8,
        halted_by_trip: bool,
    ) -> Self {
        if !link_up {
            return Self::Disconnected;
        }
        let Some(bs) = board else {
            return Self::Handshaking;
        };
        if halted_by_trip {
            return Self::Stopped;
        }
        match bs {
            BoardState::Booting => Self::WaitingPower,
            BoardState::Off => {
                if qok == QOK_ALL {
                    Self::Off
                } else {
                    Self::WaitingPower
                }
            }
            BoardState::Enabling => Self::Enabling,
            BoardState::On => {
                if qok == QOK_ALL {
                    Self::On
                } else {
                    Self::Fault
                }
            }
            BoardState::Stopped => Self::Stopped,
            BoardState::Fault | BoardState::Clearing => Self::Fault,
        }
    }
}

/// Allocation-free snapshot of a `StatusMsg` handed from `serial-io` to `rt-tick`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct StatusSnapshot {
    pub seq: u16,
    pub board_state: BoardState,
    pub drives: [DriveState; LEGS],
    pub clearable: bool,
    pub now_s: f64,
    pub off_s: f64,
    pub t_s: [f64; LEGS],
    pub q_rad: [f64; LEGS],
    pub qok: u8,
    pub tgt: u16,
    pub ack: u16,
    pub cfg: u32,
    pub fw: u32,
    pub back_mask: Option<u8>,
}

impl StatusSnapshot {
    pub fn all_drives_off(&self) -> bool {
        self.drives.iter().all(|&d| d == DriveState::Off)
    }
}

/// Per-drive encoder angle and velocity estimator (`host/session/host.py Reading`).
#[derive(Debug, Clone, Copy)]
pub struct EncoderReading {
    pub t: [f64; LEGS],
    pub q: [f64; LEGS],
    pub qd: [f64; LEGS],
    pub initialized: bool,
}

impl Default for EncoderReading {
    fn default() -> Self {
        Self::new()
    }
}

impl EncoderReading {
    pub fn new() -> Self {
        Self {
            t: [f64::NAN; LEGS],
            q: [f64::NAN; LEGS],
            qd: [0.0; LEGS],
            initialized: false,
        }
    }

    /// Takes a read at `t` in `q`, whose frame stepped by `zero_step` since the last read (a trim
    /// taken whole, #2048): the step is a change of zero, not motion, so it comes out of the
    /// difference the rate is formed from.
    pub fn update(&mut self, t: &[f64; LEGS], q: &[f64; LEGS], zero_step: &[f64; LEGS]) {
        if !self.initialized {
            self.t = *t;
            self.q = *q;
            self.qd = [0.0; LEGS];
            self.initialized = true;
            return;
        }
        for i in 0..LEGS {
            if t[i].is_finite() && (!self.t[i].is_finite() || t[i] > self.t[i]) {
                self.qd[i] = if self.t[i].is_finite() {
                    if zero_step[i] != 0.0 {
                        0.0
                    } else {
                        (q[i] - self.q[i]) / (t[i] - self.t[i])
                    }
                } else {
                    0.0
                };
            }
            self.t[i] = t[i];
            self.q[i] = q[i];
        }
    }

    /// Extrapolate crank angles to device time `dev_t`, clamped to `[0, AGE_MAX_S]`.
    pub fn at(&self, dev_t: f64) -> [f64; LEGS] {
        let mut out = [f64::NAN; LEGS];
        for i in 0..LEGS {
            let dt = (dev_t - self.t[i]).clamp(0.0, AGE_MAX_S);
            out[i] = self.q[i] + self.qd[i] * dt;
        }
        out
    }

    /// The last measured crank angles, unextrapolated (the re-seat after a host stall).
    pub fn last_measured(&self) -> [f64; LEGS] {
        self.q
    }
}

/// Fixed-capacity ring buffer of `(t, pose)` setpoints (zero heap allocation).
#[derive(Debug, Clone)]
pub struct SetpointHistory {
    entries: [(f64, [f64; LEGS]); HISTORY_LEN],
    head: usize,
    len: usize,
}

impl Default for SetpointHistory {
    fn default() -> Self {
        Self::new()
    }
}

impl SetpointHistory {
    pub fn new() -> Self {
        Self {
            entries: [(0.0, [0.0; LEGS]); HISTORY_LEN],
            head: 0,
            len: 0,
        }
    }

    pub fn push(&mut self, t: f64, pose: [f64; LEGS]) {
        let idx = (self.head + self.len) % HISTORY_LEN;
        self.entries[idx] = (t, pose);
        if self.len < HISTORY_LEN {
            self.len += 1;
        } else {
            self.head = (self.head + 1) % HISTORY_LEN;
        }
    }

    /// Latest recorded setpoint at or before `t` (falls back to oldest if `t` predates buffer).
    pub fn at(&self, t: f64) -> Option<[f64; LEGS]> {
        if self.len == 0 {
            return None;
        }
        let mut best = self.entries[self.head].1;
        for offset in 0..self.len {
            let (ts, pose) = self.entries[(self.head + offset) % HISTORY_LEN];
            if ts <= t {
                best = pose;
            } else {
                break;
            }
        }
        Some(best)
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TickInput {
    /// Protocol time of this tick, seconds: the instant the tick's pose is computed for, stamped on the TARGET it sends. Every
    /// quantity the board differences (the pose filter, a trajectory's progress, the accel and jump guards) runs on it.
    pub t: f64,
    /// Link time of this tick, seconds: the plant's clock, the one a TTL expires on, the host-stall check judges gaps on, and a
    /// STATUS frame's age is read against. On REAL (no clock file) it is `t`.
    pub link_t: f64,
    pub link_up: bool,
    pub status: Option<StatusSnapshot>,
    pub emergency_stop: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TickOutput {
    pub send_q: Option<[f64; LEGS]>,
    pub power_stop: bool,
    pub state: MachineState,
    pub mode_kind: ModeKind,
    pub pose: [f64; LEGS],
    pub q_cmd: [f64; LEGS],
    pub q_read: [f64; LEGS],
    pub unreachable: bool,
    pub lost_pose: bool,
    /// The motion in hand is a pose stream whose last target outlived its TTL: braked, and holding where the brake ended.
    pub stream_expired: bool,
    /// Pose streams that expired since the engine was made (#1876).
    pub stream_expiries: u64,
    /// Seconds since the target the plate is following was received (`Tube::aim_age_s`, link time). It goes on counting while an expired
    /// stream's stop is held, because that target is still the last one followed. NaN: no pose stream is followed.
    pub aim_age_s: f64,
    pub tripped: Option<GuardTrip>,
    pub resynced: u64,
    pub trips: u64,
    /// The pose filter's steps taken at a spacing outside the window its stop is planned for (`tag_grid::filter_spacing_window`): 0 in a
    /// run whose tags keep the loop's grid; a count here is the stream breaking what the filter's bound is proved for.
    pub spacing_violations: u64,
    /// Each leg's whole-turn relabels since the engine was made, in every board state (`ControlEngine::relabels`, #1507).
    pub relabels: [u32; LEGS],
    /// The pose filter's crank-check counts (#1515), so the host sees a step the check could not prove (#1325): steps taken although the
    /// gentlest stop failed the check too (`PoseFilter::crank_shortfalls`), steps on a plan not verified at their own spacing
    /// (`crank_unverified`, #1518), and ticks whose verification ran out of its work budget (`crank_budget_out`).
    pub crank_shortfalls: u64,
    pub crank_unverified: u64,
    pub crank_budget_out: u64,
    /// Motions abandoned since the engine was made (`ControlEngine::abandons`, #1325): `invalidate_motion` stopping a mode that was not a hold.
    pub abandons: u64,
    /// The last one: why, the mode it ended and its trajectory's id (the daemon tells the host, #1525).
    pub abandoned: Option<Abandoned>,
    /// The ticks the pose filter stood outside the tube of certified targets (`Tube::observe`, #1539): the stream the host certified leaves its
    /// error ball. `tube_streaks` counts the excursions (runs of such ticks) and `tube_exit` is where the last began, which the daemon tells the host.
    pub tube_exits: u64,
    pub tube_streaks: u64,
    pub tube_exit: Option<TubeExit>,
    /// Certified targets dropped from the tube's chain for want of room (`Tube::overflow`, #1675): zero for a stream within
    /// `CHAIN_CAP` targets of lag; the daemon tells the host with each HEALTH frame.
    pub tube_overflow: u64,
    /// The moving-gyro alarm (`gyro.rs`): the window's residual (deg; NaN while blind or idle) and what the detector is doing.
    pub gyro_resid_deg: f64,
    pub gyro_state: GyroState,
    /// Blinds of the alarm that lasted `gyro::BLIND_TELL_S` since the engine was made, and the last one, which the daemon tells the host.
    pub gyro_blinds: u64,
    pub gyro_blind: Option<BlindNote>,
}
