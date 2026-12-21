//! IPC framing over local Unix domain sockets (`AF_UNIX`). The version is `PROTOCOL`: the daemon answers a ping with
//! `pong <PROTOCOL>`, and the host refuses a daemon that speaks another (host/rtclient/machine.py open).
//!
//! Frame format: `[u32 len_le][u8 kind][payload (len - 1 bytes)]`.
//! - `0x01`: JSON control command (`IpcCommand`)
//! - `0x02`: Binary fast-path `SetPoseTarget` (`6 * f64 pose + f64 ttl_s`, 56 B)
//! - `0x81`: Binary `TelemetrySnapshot` (fixed little-endian struct)
//! - `0x82`: Binary `TapeBatch` (packed array of `TapeSample`)
//! - `0x83`: JSON event / RPC reply (`IpcEvent`)

use std::io::{self, Read, Write};

use serde::{Deserialize, Serialize};
use sp2_core::LEGS;
use sp2_core::engine::{
    Abandoned, BlindNote, EngineCmd, GyroState, MachineState, ModeKind, TubeExit,
};
use sp2_core::safety::GuardTrip;
use sp2_core::wire::{BUSES, BoardState, DriveState, HealthMsg};

use crate::link_stats::LinkCounts;

/// The protocol's version. 2 (#1327): the telemetry and the tape carry each drive's encoder read time and the board's STATUS clock (G474 s), so the
/// host's Status means the same on both runners; a v1 daemon's frames are other sizes. 3 (#1495): the
/// telemetry ends with the pose filter's spacing violations. 4 (#1507): the telemetry ends with each leg's
/// whole-turn relabel count (`relabels`), after `spacing_violations`. 5 (#1325): the telemetry ends with the link's counters (`link`, the Python
/// link's `stats`), the pose filter's crank-check counts and the engine's abandoned motions (`abandons`), after `relabels`. 6 (#1540): the
/// telemetry ends with the engine's re-aimed holds (`resynced`), after `abandons`. 7 (#1539): the telemetry ends with the ticks the pose
/// filter stood outside the tube of certified stream targets (`tube_exits`), after `resynced`, and the daemon tells each excursion (`tube_exit`). 8 (#1546): the daemon tells each change of the board's state
/// as its STATUS reports it (`board_state`: the state, the drives and the fault text), which the host logs as the Python link does (`state`).
/// 9 (#1614): every tape tick carries the engine's setpoint. 10: recovery plans require a current camera authorization to start and continue.
/// 11 (#1585): an operator can await the outcome of its own urgent board Stop.
/// 12 (#1543): a trip clears on the first on-tick after an Enable; no command clears it.
/// 13 (#1617): the telemetry ends with the moving-gyro alarm's residual (`gyro_resid_deg`) and state (`gyro_state`), after `tube_exits`.
pub const PROTOCOL: &str = "sp2.rt/13";
pub const MAX_IPC_FRAME: usize = 8 * 1024 * 1024;
pub const KIND_JSON_CMD: u8 = 0x01;
pub const KIND_BIN_POSE: u8 = 0x02;
pub const KIND_BIN_TELEMETRY: u8 = 0x81;
pub const KIND_BIN_TAPE: u8 = 0x82;
pub const KIND_JSON_EVENT: u8 = 0x83;

/// Fixed-size binary telemetry snapshot (zero-alloc on `rt-tick`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TelemetrySnapshot {
    pub t_s: f64,
    pub state: MachineState,
    pub board_state: u8,
    pub mode_kind: ModeKind,
    pub qok: u8,
    pub flags: u8, // bit0: link_up, bit1: unreachable, bit2: lost_pose, bit3: stream_expired, bit4: trim_frozen, bit5: tripped, bit6: clearable
    pub drives_packed: u16, // 2 bits per leg: 0=On, 1=Off, 2=Tripped, 3=Clearing
    pub back_byte: u8, // bit7: has_pings, bits0..5: back_mask (0 when firmware has no pings)
    pub pose: [f64; LEGS],
    pub q_cmd: [f64; LEGS],
    pub q_read: [f64; LEGS],
    /// The engine clock fit's θ (G474 s − link s), NaN until its first STATUS sample: unknown, never the fit's initial 0 (#1667).
    pub theta_s: f64,
    pub jitter_p50_ms: f32,
    pub jitter_p99_ms: f32,
    pub jitter_max_ms: f32,
    pub ticks: u64,
    pub overruns: u64,
    pub trips: u64,
    /// The config CRC the G474 reports in its latest STATUS (0: none yet, or a board with no config). The host's status carries it, so a
    /// pending ORIGIN is settled by what the board holds, never by the host's own expectation (#1331).
    pub cfg: u32,
    /// Each drive's encoder read time in the latest STATUS (G474 s; NaN: no STATUS yet). Raw: the host masks the legs qok does not set, as
    /// it does their angles (#1327: without it the host stamped every drive with this snapshot's `t_s`, and a silent drive's reads advanced).
    pub t_read: [f64; LEGS],
    /// The latest STATUS's `now` (G474 s when it went out) and `off` (its least offset of the host's frames): the board's clock, as the
    /// Python runner's Status carries them (NaN: none).
    pub board_now_s: f64,
    pub board_off_s: f64,
    /// The link time of the tick that took this snapshot (`TickInput.link_t`, what the engine's clock fit samples on: `theta_s` is the
    /// G474's clock − this clock). The host maps it onto its own clock with the least offset, as it does `t_s` (#1327; NaN: the daemon's
    /// clock file was unreadable, so the link time is unknown).
    pub link_s: f64,
    /// The pose filter's steps taken at a spacing outside the window its stops are planned for (`sp2_core::tag_grid::filter_spacing_window`):
    /// 0 in a run whose tags keep the loop's grid. Nonzero means the stream broke the bound the filter's stop is proved for (#1495).
    pub spacing_violations: u64,
    /// Each leg's whole-turn relabels the turn judge found since the daemon started, in every board state (`TickOutput::relabels`, #1507).
    /// In the same frame as `q_read`, so the host never sees a relabelled read before its count: the continuity keeper reads the count
    /// after its sample of the reads and stops following at any change (host/safety/lastpose.py), and no lost event can hide one.
    pub relabels: [u32; LEGS],
    /// The link's counters, as the serial thread counts them (`link_stats.rs`, #1325): the frame's `host.link` on this runner.
    pub link: LinkCounts,
    /// The pose filter's crank-check counts (`TickOutput::crank_shortfalls`, `crank_unverified`, `crank_budget_out`; #1515, #1325).
    pub crank_shortfalls: u64,
    pub crank_unverified: u64,
    pub crank_budget_out: u64,
    /// Motions the engine abandoned since it was made (`TickOutput::abandons`, #1325).
    pub abandons: u64,
    /// Holds the engine re-aimed where it found the machine again, on and with a pose, after a loss, a fault or an Enable
    /// (`TickOutput::resynced`, sp2-core tick.rs `follow_truth`): the frame's `resynced` on this runner (#1540).
    pub resynced: u64,
    /// Ticks the commanded pose stood farther than the certificate's error ball from the chain of certified stream targets (`TickOutput::tube_exits`,
    /// sp2-core tube.rs, #1539): zero while the stream is followed inside what the host certified.
    pub tube_exits: u64,
    /// The moving-gyro alarm's residual rotation over its window, degrees (`TickOutput::gyro_resid_deg`, sp2-core engine/gyro.rs, #1617); NaN
    /// while the alarm is not watching.
    pub gyro_resid_deg: f64,
    /// The alarm's state: `GyroState::code` (0 idle, 1 watching, 2 + `Blind` reason).
    pub gyro_state: u64,
}

pub const TELEMETRY_BYTES: usize = 8
    + 5
    + 3
    + 6 * 8 * 3
    + 8
    + 12
    + 24
    + 4
    + 6 * 8
    + 8
    + 8
    + 8
    + 8
    + 6 * 4
    + 8 * 8
    + 8
    + 3 * 8
    + 8
    + 8
    + 8
    + 8
    + 8;

impl TelemetrySnapshot {
    pub fn to_bytes(&self) -> [u8; TELEMETRY_BYTES] {
        let mut buf = [0u8; TELEMETRY_BYTES];
        let mut at = 0;
        write_f64(&mut buf, &mut at, self.t_s);
        buf[at] = self.state as u8;
        buf[at + 1] = self.board_state;
        buf[at + 2] = self.mode_kind as u8;
        buf[at + 3] = self.qok;
        buf[at + 4] = self.flags;
        let dp = self.drives_packed.to_le_bytes();
        buf[at + 5] = dp[0];
        buf[at + 6] = dp[1];
        buf[at + 7] = self.back_byte;
        at += 8; // 5 bytes + 2B drives_packed + 1B back_byte (8B aligned)
        for arr in [self.pose, self.q_cmd, self.q_read] {
            for v in arr {
                write_f64(&mut buf, &mut at, v);
            }
        }
        write_f64(&mut buf, &mut at, self.theta_s);
        write_f32(&mut buf, &mut at, self.jitter_p50_ms);
        write_f32(&mut buf, &mut at, self.jitter_p99_ms);
        write_f32(&mut buf, &mut at, self.jitter_max_ms);
        write_u64(&mut buf, &mut at, self.ticks);
        write_u64(&mut buf, &mut at, self.overruns);
        write_u64(&mut buf, &mut at, self.trips);
        write_u32(&mut buf, &mut at, self.cfg);
        for v in self.t_read {
            write_f64(&mut buf, &mut at, v);
        }
        write_f64(&mut buf, &mut at, self.board_now_s);
        write_f64(&mut buf, &mut at, self.board_off_s);
        write_f64(&mut buf, &mut at, self.link_s);
        write_u64(&mut buf, &mut at, self.spacing_violations);
        for v in self.relabels {
            write_u32(&mut buf, &mut at, v);
        }
        let l = &self.link;
        for v in [
            l.sent,
            l.dropped,
            l.status,
            l.missed,
            l.bad,
            l.losses,
            l.reconnects,
            l.enables_acked,
        ] {
            write_u64(&mut buf, &mut at, v);
        }
        write_f64(&mut buf, &mut at, l.max_gap_s);
        for v in [
            self.crank_shortfalls,
            self.crank_unverified,
            self.crank_budget_out,
            self.abandons,
            self.resynced,
            self.tube_exits,
        ] {
            write_u64(&mut buf, &mut at, v);
        }
        write_f64(&mut buf, &mut at, self.gyro_resid_deg);
        write_u64(&mut buf, &mut at, self.gyro_state);
        buf
    }

    pub fn from_bytes(buf: &[u8]) -> Option<Self> {
        if buf.len() != TELEMETRY_BYTES {
            return None;
        }
        let mut at = 0;
        let t_s = read_f64(buf, &mut at);
        let state = match buf[at] {
            0 => MachineState::Disconnected,
            1 => MachineState::Handshaking,
            2 => MachineState::WaitingPower,
            3 => MachineState::Off,
            4 => MachineState::Enabling,
            5 => MachineState::On,
            6 => MachineState::Stopped,
            7 => MachineState::Fault,
            _ => return None,
        };
        let board_state = buf[at + 1];
        let mode_kind = match buf[at + 2] {
            0 => ModeKind::Hold,
            1 => ModeKind::Trajectory,
            2 => ModeKind::PoseStream,
            _ => return None,
        };
        let qok = buf[at + 3];
        let flags = buf[at + 4];
        let drives_packed = u16::from_le_bytes([buf[at + 5], buf[at + 6]]);
        let back_byte = buf[at + 7];
        at += 8;
        let pose = core::array::from_fn(|_| read_f64(buf, &mut at));
        let q_cmd = core::array::from_fn(|_| read_f64(buf, &mut at));
        let q_read = core::array::from_fn(|_| read_f64(buf, &mut at));
        let theta_s = read_f64(buf, &mut at);
        let jitter_p50_ms = read_f32(buf, &mut at);
        let jitter_p99_ms = read_f32(buf, &mut at);
        let jitter_max_ms = read_f32(buf, &mut at);
        let ticks = read_u64(buf, &mut at);
        let overruns = read_u64(buf, &mut at);
        let trips = read_u64(buf, &mut at);
        let cfg = read_u32(buf, &mut at);
        let t_read = core::array::from_fn(|_| read_f64(buf, &mut at));
        let board_now_s = read_f64(buf, &mut at);
        let board_off_s = read_f64(buf, &mut at);
        let link_s = read_f64(buf, &mut at);
        let spacing_violations = read_u64(buf, &mut at);
        let relabels = core::array::from_fn(|_| read_u32(buf, &mut at));
        let [
            sent,
            dropped,
            status,
            missed,
            bad,
            losses,
            reconnects,
            enables_acked,
        ]: [u64; 8] = core::array::from_fn(|_| read_u64(buf, &mut at));
        let link = LinkCounts {
            sent,
            dropped,
            status,
            missed,
            bad,
            losses,
            reconnects,
            enables_acked,
            max_gap_s: read_f64(buf, &mut at),
        };
        let [
            crank_shortfalls,
            crank_unverified,
            crank_budget_out,
            abandons,
            resynced,
            tube_exits,
        ]: [u64; 6] = core::array::from_fn(|_| read_u64(buf, &mut at));
        let gyro_resid_deg = read_f64(buf, &mut at);
        let gyro_state = read_u64(buf, &mut at);
        Some(Self {
            t_s,
            state,
            board_state,
            mode_kind,
            qok,
            flags,
            drives_packed,
            back_byte,
            pose,
            q_cmd,
            q_read,
            theta_s,
            jitter_p50_ms,
            jitter_p99_ms,
            jitter_max_ms,
            ticks,
            overruns,
            trips,
            cfg,
            t_read,
            board_now_s,
            board_off_s,
            link_s,
            spacing_violations,
            relabels,
            link,
            crank_shortfalls,
            crank_unverified,
            crank_budget_out,
            abandons,
            resynced,
            tube_exits,
            gyro_resid_deg,
            gyro_state,
        })
    }
}

/// One 800 Hz tape sample streamed in batches from `rt-tick` -> `ipc-bridge` -> Python recorder.
#[derive(Debug, Clone, Copy)]
pub struct TapeSample {
    pub t_s: f64,
    pub q_cmd: [f32; LEGS],
    pub q_read: [f32; LEGS],
    pub status_seq: u16,
    pub board_state: u8,
    pub qok: u8,
    /// Each drive's encoder read time in the STATUS `status_seq` names (G474 s; NaN: none), as the telemetry's `t_read` (#1327).
    pub t_read: [f64; LEGS],
    /// The tick's link time, as the telemetry's `link_s` (NaN: unknown).
    pub link_s: f64,
    /// Engine setpoint on this tick (mm, degrees). A later guard can reject sending it.
    pub pose: [f64; LEGS],
}

pub const TAPE_SAMPLE_BYTES: usize = 8 + 24 + 24 + 4 + 6 * 8 + 8 + 6 * 8;

impl TapeSample {
    pub fn encode_into(&self, out: &mut Vec<u8>) {
        out.extend_from_slice(&self.t_s.to_le_bytes());
        for v in self.q_cmd {
            out.extend_from_slice(&v.to_le_bytes());
        }
        for v in self.q_read {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out.extend_from_slice(&self.status_seq.to_le_bytes());
        out.push(self.board_state);
        out.push(self.qok);
        for v in self.t_read {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out.extend_from_slice(&self.link_s.to_le_bytes());
        for v in self.pose {
            out.extend_from_slice(&v.to_le_bytes());
        }
    }
}

pub fn decode_fast_target(payload: &[u8]) -> Option<([f64; LEGS], f64)> {
    if payload.len() != 56 {
        return None;
    }
    let mut at = 0;
    let arr = core::array::from_fn(|_| read_f64(payload, &mut at));
    let ttl_s = read_f64(payload, &mut at);
    if !arr.iter().all(|v| v.is_finite()) || !ttl_s.is_finite() || ttl_s <= 0.0 {
        return None;
    }
    Some((arr, ttl_s))
}

/// Zero-alloc (`Copy`) command wrapper carrying an optional IPC request id for real engine ACKs.
#[derive(Debug, Clone, Copy)]
pub struct RtCommand {
    pub ipc_id: Option<u64>,
    pub action: RtAction,
}

#[derive(Debug, Clone, Copy)]
pub enum RtAction {
    Engine(EngineCmd),
    StartRecovery { traj_id: u64, expires_at: f64 },
    RenewRecovery { traj_id: u64, expires_at: f64 },
}

/// Zero-alloc (`Copy`) event from `rt-tick` to `ipc-bridge` (formatted into JSON off-RT).
#[derive(Debug, Clone, Copy)]
pub enum RtEvent {
    CmdReply {
        id: u64,
        ok: bool,
        code: &'static str,
    },
    TrajReply {
        id: u64,
        ok: bool,
        samples: usize,
        busy: bool,
        not_driving: bool,
    },
    Trip(GuardTrip),
    /// The engine abandoned the motion in hand (`ControlEngine::invalidate_motion`, #1525).
    Abandoned(Abandoned),
    /// The commanded pose left the tube of certified stream targets (`Tube::observe`, #1539): the first tick of an excursion.
    TubeExit(TubeExit),
    /// The moving-gyro alarm has been blind for longer than a gap and its refill (`GyroAlarm::last_blind`).
    GyroBlind(BlindNote),
}

/// A mode's word on the wire (`motion_abandoned`'s `mode`), as the host matches it: fixed here, not the enum's Debug name.
fn mode_word(mode: ModeKind) -> &'static str {
    match mode {
        ModeKind::Hold => "Hold",
        ModeKind::Trajectory => "Trajectory",
        ModeKind::PoseStream => "PoseStream",
    }
}

impl RtEvent {
    pub fn into_ipc(self) -> IpcEvent {
        match self {
            Self::CmdReply { id, ok, code } => IpcEvent::Reply {
                id,
                ok,
                text: code.to_string(),
            },
            Self::TrajReply {
                id,
                ok,
                samples,
                busy,
                not_driving,
            } => IpcEvent::Reply {
                id,
                ok,
                text: if ok {
                    format!("loaded {samples} samples")
                } else if busy {
                    "cannot load trajectory while another trajectory is playing".to_string()
                } else if not_driving {
                    "driving not allowed: a hold, a pending stop, a host stall or the link refuses drives".to_string()
                } else {
                    "trajectory invalid or exceeds capacity".to_string()
                },
            },
            Self::Trip(trip) => IpcEvent::Trip {
                reason: trip.to_string(),
            },
            Self::TubeExit(e) => IpcEvent::TubeExit {
                pose: e.pose,
                dist_mm: e.dist,
            },
            Self::GyroBlind(n) => IpcEvent::GyroBlind {
                state: GyroState::Blind(n.cause).code(),
                since_link_s: n.since_link_s,
                blind_s: n.blind_s,
            },
            Self::Abandoned(a) => IpcEvent::MotionAbandoned {
                reason: a.cause.to_string(),
                mode: mode_word(a.mode).to_string(),
                traj_id: a.traj_id,
            },
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ConfigPatch {
    pub addr: [u8; LEGS],
    pub sign: [i8; LEGS],
    pub turns: [i16; LEGS],
    pub current: [u16; LEGS],
    pub q_ref: Option<[Option<f32>; LEGS]>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "cmd", rename_all = "snake_case", deny_unknown_fields)]
pub enum IpcCommand {
    Ping {
        id: u64,
    },
    Stop {
        id: u64,
    },
    /// Like Stop, but the reply is the board's result, correlated to this request.
    StopConfirm {
        id: u64,
    },
    Hold {
        id: u64,
    },
    /// The explicit request for a new motion (SC3, #1199): ends the board's host-silence hold with a MOTION naming it. Answered ok with no
    /// frame when the board reports no hold; refused when the board refuses (its hold changed).
    ResumeMotion {
        id: u64,
    },
    Power {
        id: u64,
        action: String,
        leg: Option<u8>,
    },
    Origin {
        id: u64,
        turns: [i16; LEGS],
    },
    Config {
        id: u64,
        cfg: ConfigPatch,
    },
    /// The board already holds `cfg` (its reported CRC equals the patch's): the daemon takes it as its expected config, writing no frame.
    /// Refused with the reason, and nothing changed, unless the board's latest STATUS reports that CRC (#1331).
    Adopt {
        id: u64,
        cfg: ConfigPatch,
    },
    /// The config CRCs the board may keep without a CONFIG over them (a calibration journal's pending ORIGIN, #1348): the daemon owns the
    /// set; the host's spawn config seeds it and this replaces it (realsession clears it once reconcile settles the journal).
    Adoptable {
        id: u64,
        crcs: Vec<u32>,
    },
    /// The reference every CONFIG the daemon writes carries (the handshake's, a resend after a G474 reboot): where the host last saw each
    /// crank at rest, as its keeper names it (host/safety/lastpose.py `boot_ref`, else home). The host owns it and sends it whenever it
    /// moves; the daemon stores it and derives nothing from the board's reads (#1513).
    QRef {
        id: u64,
        q_ref: [Option<f32>; LEGS],
    },
    Diag {
        id: u64,
        wait_s: f64,
    },
    Fan {
        id: u64,
        level: u16,
    },
    Light {
        id: u64,
        level: u16,
    },
    Mpwr {
        id: u64,
        level: u8,
    },
    Aux {
        id: u64,
        text: String,
    },
    LoadTrajectory {
        id: u64,
        traj_id: u64,
        dt: f64,
        poses: Vec<[f64; LEGS]>,
        #[serde(default)]
        recovery: bool,
    },
    StartTrajectory {
        id: u64,
    },
    StartRecovery {
        id: u64,
        traj_id: u64,
        expires_at: f64,
    },
    RenewRecovery {
        id: u64,
        traj_id: u64,
        expires_at: f64,
    },
    SetCalZero {
        id: u64,
        cal: Option<[f64; LEGS]>,
    },
    Shutdown {
        id: u64,
    },
}

/// One HEALTH frame of the G474 (IpcEvent::Health, #1346 A3): the board's counters and tails as the host reads them. The field names are
/// wire.HealthMsg's (host/base/linkvocab.py), so the host's `_on_health` decodes the event as it decodes a frame it reads itself. Lists are
/// JSON arrays; `fan` and `mpwr` are objects; `ambiguous` is in radians, as host/link/wireamb.py decodes it.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HealthEvent {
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
    pub fan: Option<FanEvent>,
    pub mpwr: Option<MpwrEvent>,
    pub ambiguous: Option<[Option<f64>; LEGS]>,
    pub down: Option<[u32; 4]>,
    pub quiet: Option<(u32, u8, u16)>,
    pub tgt: Option<[u32; 3]>,
    /// The daemon's own counts at the moment the ipc thread sends this frame (#1675), stamped by `HealthEvent::stamped`:
    /// telemetry snapshots the rt thread's ring had no room for since the daemon started, and certified tube targets dropped
    /// for want of room (`TickOutput::tube_overflow`). Not board fields: the host reads them as the daemon's, never as the
    /// G474's counters.
    pub telem_dropped: u64,
    pub tube_overflow: u64,
    /// The receipt on the daemon's wall clock (wall s: the clock telemetry `t_s` is stamped with, rt_loop.rs), read by serial-io with the serial
    /// bytes that carried the frame. The host's liveness and silence read the link-time receipt (`rx_link_s`); this one is kept for the
    /// wall-clock record. A receipt that is not finite goes out as null, which the host refuses.
    pub rx_s: f64,
    /// The receipt on link time (the clock telemetry `link_s` is stamped with). The host maps it with the link offset (`_link_off`), which
    /// is the mapping that lands on the host clock on SIM as on REAL. NaN when the emulator's clock file is unreadable; that goes out as null.
    pub rx_link_s: f64,
}

/// The fan's tail of a HEALTH frame (FanState: `seq` is 0 there).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FanEvent {
    pub seq: u16,
    pub level: u16,
    pub pm: u16,
    pub duty: u16,
    pub kick: bool,
}

/// The motor supply's tail of a HEALTH frame (MpwrState: `seq` is 0 there).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MpwrEvent {
    pub seq: u16,
    pub on: bool,
    pub ms: u32,
    pub dwell_ms: u16,
}

impl HealthEvent {
    /// The event for one decoded HEALTH frame, received at `rx_s` (wall s). The ambiguity goes from tenths of a degree (the wire) to radians
    /// (the host's decode).
    pub fn of(h: &HealthMsg, rx_s: f64, rx_link_s: f64) -> Self {
        Self {
            seq: h.seq,
            f5_deferred: h.f5_deferred,
            f5_clipped: h.f5_clipped,
            stray: h.stray,
            bad_crc: h.bad_crc,
            tx_refused: h.tx_refused,
            tec: h.tec,
            rec: h.rec,
            asks: h.asks,
            misses: h.misses,
            skips: h.skips,
            slips: h.slips,
            giveups: h.giveups,
            reset: h.reset,
            up_ms: h.up_ms,
            turns: h.turns,
            turns_crc: h.turns_crc,
            aux: h.aux,
            fan: h.fan.map(|f| FanEvent {
                seq: f.seq,
                level: f.level,
                pm: f.pm,
                duty: f.duty,
                kick: f.kick,
            }),
            mpwr: h.mpwr.map(|m| MpwrEvent {
                seq: m.seq,
                on: m.on,
                ms: m.ms,
                dwell_ms: m.dwell_ms,
            }),
            ambiguous: h
                .ambiguous
                .map(|a| a.map(|d| d.map(|t| (f64::from(t) / 10.0).to_radians()))),
            down: h.down,
            quiet: h.quiet,
            tgt: h.tgt,
            telem_dropped: 0,
            tube_overflow: 0,
            rx_s,
            rx_link_s,
        }
    }

    /// This frame with the daemon's drop counts as of now (#1675): stamped by the ipc thread as it sends, so each HEALTH frame
    /// the host reads carries the totals at its sending, not at its receipt.
    pub fn stamped(mut self, telem_dropped: u64, tube_overflow: u64) -> Self {
        self.telem_dropped = telem_dropped;
        self.tube_overflow = tube_overflow;
        self
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum IpcEvent {
    Reply {
        id: u64,
        ok: bool,
        text: String,
    },
    /// Outcome of a steady CONFIG that no client waits on (`serial_handshake::ReplyTo::Steady`): its REPLY,
    /// or ok false when it was not written or no REPLY came in time. The host logs it (rule 13).
    ConfigReply {
        seq: u16,
        ok: bool,
        text: String,
    },
    /// How a stop the daemon wrote to the board ended (`stop_owed::outcome`, #1303): `cause` names who decided it (operator, client_eof,
    /// connect, link_loss, trip); `ok` when the board took it, `refused` when it answered with a refusal, neither when it was not written
    /// or no reply came; `text` says which, with the board's words. Sent where the stop is written when no reply can follow, else where
    /// its reply (or the reply's absence) is known. One that no client was connected to hear goes to the next client (ipc.rs `Held`).
    StopOutcome {
        cause: String,
        ok: bool,
        refused: bool,
        text: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        token: Option<u64>,
    },
    AuxLine {
        seq: u16,
        text: String,
        /// Serial receipt on the same link clock as tape samples and HEALTH.
        #[serde(default)]
        rx_link_s: Option<f64>,
    },
    /// The link to the board came up, or is down (`reason`). `lost`: this down report ends a connection that was up, the loss the daemon
    /// counts (`LinkStats::lost`; not a shutdown), which the host logs as the Python link does (`lost`, #1538). A one-shot event: one
    /// pushed before a client connected is not heard, so the host cannot tell the edge from the reports alone.
    LinkState {
        up: bool,
        reason: String,
        #[serde(default)]
        lost: bool,
    },
    MotorSupply {
        on: bool,
    },
    /// The G474's HEALTH frame (10 Hz): the host's view of the board's counters and tails (HealthEvent, #1346 A3).
    Health(Box<HealthEvent>),
    BoardFault {
        fault: Option<String>,
    },
    /// The board's state changed on a STATUS read in steady state, or the fault text became a new non-empty one under the same state (`board_state`,
    /// #1546): the state it reports now, the drives and the fault text of that same STATUS. The first STATUS of a connection reports its state too:
    /// the host, which keeps the state it last saw across connections, decides whether that is a change. Told on the change, not sampled: a state
    /// that lasts a few ms (`enabling`) is told.
    BoardState {
        state: String,
        drives: Vec<String>,
        fault: Option<String>,
    },
    Trip {
        reason: String,
    },
    /// The engine abandoned the motion in hand (`mode`: Trajectory or PoseStream, as the telemetry's mode kinds) for `reason` (#1525): the host
    /// ends its move `dropped` with it.
    MotionAbandoned {
        reason: String,
        mode: String,
        /// The id the host loaded the dropped trajectory under (`load_trajectory`); null for a stream. The host ends only that
        /// trajectory's move (host/served/realhold.py `daemon_dropped`).
        traj_id: Option<u64>,
    },
    /// The commanded pose left the tube of certified stream targets (`tube_exit`, #1539): the first tick of an excursion, the pose it stood at and
    /// its distance (mm, the certificate's ball metric) from the chain; the telemetry's `tube_exits` counts every tick outside.
    TubeExit {
        pose: [f64; LEGS],
        dist_mm: f64,
    },
    /// The moving-gyro alarm, driven, has been blind for `blind_s` (since link time `since_link_s`): told once per blind. `state` is the
    /// telemetry's `gyro_state` code of the cause (`GyroState::code`), which the host names (`GYRO_STATES`).
    GyroBlind {
        state: u64,
        since_link_s: f64,
        blind_s: f64,
    },
    /// A silence of the link reader (`link_watch`, #1272): `ms` from the reader's last pass before it to the pass that ends it (or to its
    /// exit), or, when `open`, to the watch's look while it still goes on at OPEN_S. `blind_ms`: how long the watch had not looked before
    /// this report. The counters are the daemon's over the silence, from the look before its first pass. `phase` is the phase the reader
    /// was in when the watch held the silence; None where the watch never held it, as the phase is then not known. `core_wait_ms` is
    /// None where the kernel does not say.
    ThreadStall {
        thread: String,
        ms: f64,
        open: bool,
        blind_ms: f64,
        majflt: u64,
        csw: u64,
        core_wait_ms: Option<f64>,
        phase: Option<String>,
    },
    /// A run gap of the daemon (`link_watch` RunGap, #1303): its watch thread woke `ms` later than its period, at least RUN_GAP_S, so for
    /// that long the OS ran none of its work it could see (the host logs it as `process_stall`, the Python hub's own). The counters are
    /// the daemon's over the gap; `core_wait_ms` is the time it waited for a core (None where the kernel does not say): near `ms`, the
    /// machine's other load held it off.
    ProcessStall {
        ms: f64,
        majflt: u64,
        csw: u64,
        core_wait_ms: Option<f64>,
    },
    /// The silence of the link reader reached HOLD_S: the host asks for the machine's picture, once per silence (#1272).
    ThreadHold {
        thread: String,
        phase: String,
    },
    Fatal {
        reason: String,
    },
    /// A raw log segment opened: its anchor (`rawlog::RawAnchor`). `t` is null where the link clock was unreadable.
    RawSegment {
        segment: u64,
        t: Option<f64>,
        wall: f64,
        mono: f64,
        scale: Option<f64>,
    },
    /// The raw log has been silent for `for_s` seconds while the link is up (`rawlog::QuietWatch`).
    RawSilent {
        for_s: f64,
    },
    /// The silence of the raw log ended: bytes were appended again, or the link went down.
    RawResumed,
    /// Telemetry frames this client did not get because its socket was behind: the running total for the session, at most once
    /// a second, sent once the queue has room (`client_out::ClientOut`, #1328).
    TelemetryDropped {
        dropped: u64,
    },
    /// Tape samples (800 Hz) the daemon dropped since this client connected because its tape ring was full: the running total, at most
    /// once a second, sent once the queue has room. The ring holds 2048 samples, about 2.56 s; a client that stops reading for longer
    /// than that, and whose queue is half full of tape, leaves a gap in the tape that this event names (#1328).
    TapeDropped {
        dropped: u64,
    },
    /// One-shot events (`LinkState`, `Reply`, `BoardFault`, ...) the daemon's serial thread, rt thread or link watch could not queue because
    /// the ring to the IPC thread was full: the running total since this client connected, at most once a second, sent once the queue has
    /// room (`event_tx::EventTx`, #1458). A reply that never arrives may be one of them.
    EventsDropped {
        dropped: u64,
    },
    /// Records the raw log did not write (its ring was full, or it had stopped): the running total, at most once a second
    /// (`rawlog::HealthWatch`, #1445).
    RawDropped {
        dropped: u64,
    },
    /// The raw log stopped writing, once: how many write errors, the records dropped so far, and the first error.
    RawFailed {
        errors: u64,
        dropped: u64,
        reason: String,
    },
}

pub fn pack_drives(drives: [DriveState; LEGS]) -> u16 {
    let mut out = 0u16;
    for (i, d) in drives.iter().enumerate() {
        out |= ((*d as u16) & 0x3) << (2 * i);
    }
    out
}

pub fn board_state_code(bs: Option<BoardState>) -> u8 {
    bs.map_or(0xFF, |s| s as u8)
}

pub fn write_ipc_frame(w: &mut impl Write, kind: u8, payload: &[u8]) -> io::Result<()> {
    let total = 1usize
        .checked_add(payload.len())
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "frame too large"))?;
    if total > MAX_IPC_FRAME {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "ipc frame exceeds MAX_IPC_FRAME",
        ));
    }
    w.write_all(&(total as u32).to_le_bytes())?;
    w.write_all(&[kind])?;
    w.write_all(payload)
}

/// Incremental non-blocking IPC frame reader: preserves partial bytes across `WouldBlock`
/// so large or fragmented frames never desynchronize the UDS byte stream.
pub struct FrameReader {
    hdr: [u8; 4],
    hdr_got: usize,
    body: Vec<u8>,
    body_want: usize,
    body_got: usize,
}

impl Default for FrameReader {
    fn default() -> Self {
        Self::new()
    }
}

impl FrameReader {
    pub fn new() -> Self {
        Self {
            hdr: [0u8; 4],
            hdr_got: 0,
            body: Vec::new(),
            body_want: 0,
            body_got: 0,
        }
    }

    /// Try to read the next complete `(kind, payload)` frame without blocking.
    /// Returns `Ok(None)` on `WouldBlock`/`Interrupted`, `Err(UnexpectedEof)` on EOF.
    pub fn try_read(&mut self, r: &mut impl Read) -> io::Result<Option<(u8, Vec<u8>)>> {
        loop {
            if self.body_want == 0 {
                match r.read(&mut self.hdr[self.hdr_got..]) {
                    Ok(0) => {
                        return Err(io::Error::new(
                            io::ErrorKind::UnexpectedEof,
                            "ipc client EOF",
                        ));
                    }
                    Ok(n) => {
                        self.hdr_got += n;
                        if self.hdr_got < 4 {
                            continue;
                        }
                        let total = u32::from_le_bytes(self.hdr) as usize;
                        if total == 0 || total > MAX_IPC_FRAME {
                            return Err(io::Error::new(
                                io::ErrorKind::InvalidData,
                                format!("invalid ipc frame length {total}"),
                            ));
                        }
                        self.body_want = total;
                        self.body_got = 0;
                        self.body.resize(total, 0);
                    }
                    Err(e)
                        if matches!(
                            e.kind(),
                            io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                        ) =>
                    {
                        return Ok(None);
                    }
                    Err(e) => return Err(e),
                }
            } else {
                match r.read(&mut self.body[self.body_got..self.body_want]) {
                    Ok(0) => {
                        return Err(io::Error::new(
                            io::ErrorKind::UnexpectedEof,
                            "ipc client EOF mid-frame",
                        ));
                    }
                    Ok(n) => {
                        self.body_got += n;
                        if self.body_got < self.body_want {
                            continue;
                        }
                        let full = std::mem::take(&mut self.body);
                        self.hdr_got = 0;
                        self.body_want = 0;
                        self.body_got = 0;
                        let kind = full[0];
                        return Ok(Some((kind, full[1..].to_vec())));
                    }
                    Err(e)
                        if matches!(
                            e.kind(),
                            io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                        ) =>
                    {
                        return Ok(None);
                    }
                    Err(e) => return Err(e),
                }
            }
        }
    }
}

fn write_f64(b: &mut [u8], at: &mut usize, v: f64) {
    b[*at..*at + 8].copy_from_slice(&v.to_le_bytes());
    *at += 8;
}
fn write_f32(b: &mut [u8], at: &mut usize, v: f32) {
    b[*at..*at + 4].copy_from_slice(&v.to_le_bytes());
    *at += 4;
}
fn write_u32(b: &mut [u8], at: &mut usize, v: u32) {
    b[*at..*at + 4].copy_from_slice(&v.to_le_bytes());
    *at += 4;
}
fn write_u64(b: &mut [u8], at: &mut usize, v: u64) {
    b[*at..*at + 8].copy_from_slice(&v.to_le_bytes());
    *at += 8;
}
fn read_f64(b: &[u8], at: &mut usize) -> f64 {
    let x = f64::from_le_bytes(b[*at..*at + 8].try_into().unwrap_or([0; 8]));
    *at += 8;
    x
}
fn read_f32(b: &[u8], at: &mut usize) -> f32 {
    let x = f32::from_le_bytes(b[*at..*at + 4].try_into().unwrap_or([0; 4]));
    *at += 4;
    x
}
fn read_u32(b: &[u8], at: &mut usize) -> u32 {
    let x = u32::from_le_bytes(b[*at..*at + 4].try_into().unwrap_or([0; 4]));
    *at += 4;
    x
}
fn read_u64(b: &[u8], at: &mut usize) -> u64 {
    let x = u64::from_le_bytes(b[*at..*at + 8].try_into().unwrap_or([0; 8]));
    *at += 8;
    x
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;
    use sp2_core::wire::{FanState, MpwrState};
    use std::collections::BTreeSet;

    /// The host matches these words (host/served/realhold.py `daemon_dropped`): a renamed variant must not change the wire (#1525).
    #[test]
    fn an_abandon_goes_out_with_fixed_mode_words_and_its_trajectory_id() {
        use sp2_core::engine::{Abandon, Abandoned};
        let event = |mode, traj_id| {
            serde_json::to_value(
                RtEvent::Abandoned(Abandoned {
                    cause: Abandon::LinkClockUnreadable,
                    mode,
                    traj_id,
                })
                .into_ipc(),
            )
            .expect("serializes")
        };
        let v = event(ModeKind::Trajectory, Some(7));
        assert_eq!(v["event"], "motion_abandoned");
        assert_eq!(v["reason"], "the link clock could not be read");
        assert_eq!(
            (v["mode"].as_str(), v["traj_id"].as_u64()),
            (Some("Trajectory"), Some(7))
        );
        let v = event(ModeKind::PoseStream, None);
        assert_eq!(
            (v["mode"].as_str(), v["traj_id"].is_null()),
            (Some("PoseStream"), true)
        );
        assert_eq!(mode_word(ModeKind::Hold), "Hold");
    }

    /// A trip clears on the first on-tick after an Enable and by no command: a client that sends `clear_trip` gets an invalid command, not a clear.
    #[test]
    fn the_clear_trip_command_is_gone() {
        assert!(serde_json::from_str::<IpcCommand>(r#"{"cmd":"clear_trip","id":1}"#).is_err());
    }

    /// The host matches `tube_exit` (host/rtclient/machine.py `_on_tube_exit`): the word and the fields are the wire (#1539).
    #[test]
    fn a_tube_exit_goes_out_with_its_pose_and_distance() {
        let pose = [1.0, 2.0, 3.0, 0.5, -0.5, 0.25];
        let v = serde_json::to_value(RtEvent::TubeExit(TubeExit { pose, dist: 2.75 }).into_ipc())
            .expect("serializes");
        assert_eq!(v["event"], "tube_exit");
        assert_eq!(v["dist_mm"], 2.75);
        assert_eq!(v["pose"], serde_json::json!(pose));
    }

    /// The host matches `board_state` (host/rtclient/machine.py `_on_board_state`): the word and the fields are the wire (#1546).
    #[test]
    fn a_board_state_goes_out_with_its_drives_and_fault() {
        let v = serde_json::to_value(IpcEvent::BoardState {
            state: "fault".into(),
            drives: vec!["on".into(), "tripped".into()],
            fault: Some("leg 2: stall".into()),
        })
        .expect("serializes");
        assert_eq!(v["event"], "board_state");
        assert_eq!(v["state"], "fault");
        assert_eq!(v["drives"], serde_json::json!(["on", "tripped"]));
        assert_eq!(v["fault"], "leg 2: stall");
    }

    /// The host matches `gyro_blind` (host/rtclient/machine.py `_on_gyro_blind`): the word, the fields and the state code are the wire.
    #[test]
    fn a_gyro_blind_goes_out_with_its_state_code_and_times() {
        use sp2_core::engine::gyro::Blind;
        let note = BlindNote {
            cause: Blind::Range,
            since_link_s: 12.5,
            blind_s: 1.0,
        };
        let v = serde_json::to_value(RtEvent::GyroBlind(note).into_ipc()).expect("serializes");
        assert_eq!(v["event"], "gyro_blind");
        assert_eq!(v["state"], 6, "Range is code 6: GYRO_STATES[6]");
        assert_eq!(v["since_link_s"], 12.5);
        assert_eq!(v["blind_s"], 1.0);
    }

    #[test]
    fn a_tape_sample_is_its_size_and_ends_with_each_drives_read_time_and_the_ticks_link_time() {
        let t_read = [1.0, 1.5, 1.25, 1.75, 1.125, 1.875];
        let mut out = Vec::new();
        TapeSample {
            t_s: 9.0,
            q_cmd: [0.0; LEGS],
            q_read: [0.0; LEGS],
            status_seq: 7,
            board_state: 3,
            qok: 0x3F,
            t_read,
            link_s: 2.25,
            pose: [3.0; LEGS],
        }
        .encode_into(&mut out);
        assert_eq!(out.len(), TAPE_SAMPLE_BYTES);
        let (words, _) = out[TAPE_SAMPLE_BYTES - 104..].as_chunks::<8>();
        let tail: Vec<f64> = words.iter().map(|b| f64::from_le_bytes(*b)).collect();
        assert_eq!(tail[..LEGS], t_read);
        assert_eq!(tail[LEGS], 2.25);
        assert_eq!(tail[LEGS + 1..], [3.0; LEGS]);
    }

    /// The event's golden shape: its keys are the host's HealthMsg fields plus the tag, the two receipts, and the daemon's two
    /// drop counts (#1675). tests/test_rtclient_health.py reads the same file.
    const GOLDEN: &str = include_str!("../../../../tests/fixtures/ipc_health_event.json");

    fn frame() -> HealthMsg {
        HealthMsg {
            seq: 7,
            f5_deferred: 1,
            f5_clipped: 2,
            stray: 3,
            bad_crc: 4,
            tx_refused: 5,
            tec: [6, 7],
            rec: [8, 9],
            asks: [10; LEGS],
            misses: [11; LEGS],
            skips: [12; LEGS],
            slips: [13; LEGS],
            giveups: [14; LEGS],
            reset: Some(3),
            up_ms: Some(500),
            turns: Some([1, -2, 3, 0, 0, 0]),
            turns_crc: Some(0xBEEF),
            aux: Some([1, 2, 3, 4, 5, 6, 7]),
            fan: Some(FanState {
                seq: 0,
                level: 500,
                pm: 480,
                duty: 470,
                kick: false,
            }),
            mpwr: Some(MpwrState {
                seq: 0,
                on: true,
                ms: 1200,
                dwell_ms: 0,
            }),
            ambiguous: Some([None, Some(15), None, None, None, None]),
            down: Some([0, 1, 0, 2]),
            quiet: Some((3, 1, 250)),
            tgt: Some([4, 0, 1]),
        }
    }

    fn keys(v: &serde_json::Value) -> BTreeSet<String> {
        v.as_object().expect("an object").keys().cloned().collect()
    }

    #[test]
    fn a_health_event_has_the_host_fields_and_the_ambiguity_in_radians() {
        let v = serde_json::to_value(IpcEvent::Health(Box::new(HealthEvent::of(
            &frame(),
            2.5,
            1.5,
        ))))
        .expect("serializes");
        let golden: serde_json::Value = serde_json::from_str(GOLDEN).expect("the golden parses");
        assert_eq!(keys(&v), keys(&golden));
        assert_eq!(v["event"], "health");
        assert_eq!(v["rx_s"], 2.5);
        assert_eq!(v["rx_link_s"], 1.5);
        assert_eq!(v["quiet"], serde_json::json!([3, 1, 250]));
        assert_eq!(v["fan"]["kick"], false);
        assert_eq!(v["mpwr"]["dwell_ms"], 0);
        assert!(v["ambiguous"][0].is_null());
        let rad = v["ambiguous"][1].as_f64().expect("a delta");
        assert!((rad - 1.5_f64.to_radians()).abs() < 1e-12, "{rad}");
    }

    #[test]
    fn a_health_frame_keeps_its_receipt_on_the_wall_clock() {
        let v = serde_json::to_value(HealthEvent::of(&frame(), 2.0, 1.0)).expect("serializes");
        assert_eq!(v["rx_s"], 2.0);
        assert_eq!(v["rx_link_s"], 1.0);
        let unreadable = serde_json::to_value(HealthEvent::of(&frame(), f64::NAN, f64::NAN))
            .expect("serializes");
        assert!(
            unreadable["rx_s"].is_null(),
            "a receipt that is not finite goes out as null, which the host refuses"
        );
        assert!(
            unreadable["rx_link_s"].is_null(),
            "a link receipt that is not finite goes out as null, which the host reads as untimed"
        );
    }

    /// #1420: a consumer stalled past the health ring's 64 slots gets the newest 64 frames (a full ring drops its oldest and counts it), so
    /// the last frame, with the G474's latest latched ambiguity, is never the one lost. Each keeps its own receipt, so the backlog reads as
    /// old as it waited, never as the current state.
    #[test]
    fn a_stalled_consumer_gets_each_frame_with_its_own_receipt() {
        let refused = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
        let ring = crate::health_ring::DropOldestRing::new(
            crate::health_ring::HEALTH_SLOTS,
            std::sync::Arc::clone(&refused),
        );
        for i in 0..70 {
            ring.push(HealthEvent::of(
                &frame(),
                f64::from(i) * 0.1,
                f64::from(i) * 0.1,
            ));
        }
        let receipts: Vec<f64> = std::iter::from_fn(|| ring.pop())
            .map(|ev| ev.rx_s)
            .collect();
        assert_eq!(
            receipts.len(),
            64,
            "the ring holds its 64 slots, the newest frames"
        );
        assert_eq!(
            refused.load(std::sync::atomic::Ordering::Relaxed),
            6,
            "each of the 6 oldest frames evicted is counted"
        );
        assert!(
            (receipts[0] - 0.6).abs() < 1e-9 && (receipts[63] - 6.9).abs() < 1e-9,
            "{receipts:?}"
        );
    }

    /// A load refused because the machine is not driving reads as that, not as an invalid trajectory (#1508).
    #[test]
    fn a_load_refused_for_driving_says_driving_not_allowed() {
        let event = RtEvent::TrajReply {
            id: 8,
            ok: false,
            samples: 3,
            busy: false,
            not_driving: true,
        }
        .into_ipc();
        assert!(
            matches!(&event, IpcEvent::Reply { ok: false, text, .. } if text.starts_with("driving not allowed")),
            "{event:?}"
        );
    }
}
