use sp2_core::LEGS;
use sp2_core::engine::{MachineState, ModeKind};
use sp2_core::safety::GuardTrip;
use sp2_core::wire::{BoardState, DriveState};

use crate::link_stats::LinkCounts;

/// Fixed-size binary telemetry snapshot (zero-alloc on `rt-tick`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TelemetrySnapshot {
    pub t_s: f64,
    pub state: MachineState,
    pub board_state: u8,
    pub mode_kind: ModeKind,
    pub qok: u8,
    pub flags: u8, // bit0: link_up, bit1: unreachable, bit2: lost_pose, bit3: stream_expired, bit4: trim_frozen, bit5: tripped, bit6: clearable, bit7: the trip is the gyro guard's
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
    /// Pose streams whose last target outlived its TTL (`TickOutput::stream_expiries`, #1876): each a stop the host did not ask for.
    pub stream_expiries: u64,
    /// The moving-gyro alarm's residual rotation over its window, degrees (`TickOutput::gyro_resid_deg`, sp2-core engine/gyro.rs, #1617); NaN
    /// while the alarm is not watching.
    pub gyro_resid_deg: f64,
    /// The alarm's state: `GyroState::code` (0 idle, 1 watching, 2 + `Blind` reason).
    pub gyro_state: u64,
    /// The age of the command the plate is following, ms of link time (`TickOutput::aim_age_s`): since the daemon received it. NaN: no pose
    /// stream is followed.
    pub aim_age_ms: f64,
    /// The firmware id the G474 reports in its latest STATUS (0 with no STATUS: the link is down then, and the host reads no status). The
    /// host's status carries it, so a recording names the image that made it (#1860).
    pub fw: u32,
    /// How many times the engine dropped its trim since it was made (`ControlEngine::trim_drops`, #1995): a count nothing takes
    /// back, not a freeze at the dropped value either, so the host learns of every drop the daemon makes.
    pub trim_drops: u64,
    /// Whether the engine now drives with no trim at all while one is owed (`ControlEngine::drives_without_trim`, #1995), as 0/1.
    pub trim_without: u64,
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
    + 8
    + 8
    + 8
    + 4
    + 8
    + 8;

#[cfg(test)]
impl TelemetrySnapshot {
    /// Every field at its zero: a frame for the tests that only pass one along.
    pub(crate) fn zero() -> Self {
        TelemetrySnapshot {
            t_s: 0.0,
            state: MachineState::Disconnected,
            board_state: 0,
            mode_kind: ModeKind::Hold,
            qok: 0,
            flags: 0,
            drives_packed: 0,
            back_byte: 0,
            pose: [0.0; LEGS],
            q_cmd: [0.0; LEGS],
            q_read: [0.0; LEGS],
            theta_s: 0.0,
            jitter_p50_ms: 0.0,
            jitter_p99_ms: 0.0,
            jitter_max_ms: 0.0,
            ticks: 0,
            overruns: 0,
            trips: 0,
            cfg: 0,
            t_read: [0.0; LEGS],
            board_now_s: 0.0,
            board_off_s: 0.0,
            link_s: 0.0,
            spacing_violations: 0,
            relabels: [0; LEGS],
            link: Default::default(),
            crank_shortfalls: 0,
            crank_unverified: 0,
            crank_budget_out: 0,
            abandons: 0,
            resynced: 0,
            tube_exits: 0,
            stream_expiries: 0,
            gyro_resid_deg: 0.0,
            gyro_state: 0,
            aim_age_ms: 0.0,
            fw: 0,
            trim_drops: 0,
            trim_without: 0,
        }
    }
}

impl TelemetrySnapshot {
    /// The bits of `flags` a guard's trip sets: 5, tripped; 7, the trip is the gyro guard's.
    pub fn trip_flags(trip: Option<GuardTrip>) -> u8 {
        let gyro = matches!(trip, Some(GuardTrip::GyroResidual { .. }));
        (u8::from(trip.is_some()) << 5) | (u8::from(gyro) << 7)
    }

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
            self.stream_expiries,
        ] {
            write_u64(&mut buf, &mut at, v);
        }
        write_f64(&mut buf, &mut at, self.gyro_resid_deg);
        write_u64(&mut buf, &mut at, self.gyro_state);
        write_f64(&mut buf, &mut at, self.aim_age_ms);
        write_u32(&mut buf, &mut at, self.fw);
        write_u64(&mut buf, &mut at, self.trim_drops);
        write_u64(&mut buf, &mut at, self.trim_without);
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
            stream_expiries,
        ]: [u64; 7] = core::array::from_fn(|_| read_u64(buf, &mut at));
        let gyro_resid_deg = read_f64(buf, &mut at);
        let gyro_state = read_u64(buf, &mut at);
        let aim_age_ms = read_f64(buf, &mut at);
        let fw = read_u32(buf, &mut at);
        let trim_drops = read_u64(buf, &mut at);
        let trim_without = read_u64(buf, &mut at);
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
            stream_expiries,
            gyro_resid_deg,
            gyro_state,
            aim_age_ms,
            fw,
            trim_drops,
            trim_without,
        })
    }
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
pub(super) fn read_f64(b: &[u8], at: &mut usize) -> f64 {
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
