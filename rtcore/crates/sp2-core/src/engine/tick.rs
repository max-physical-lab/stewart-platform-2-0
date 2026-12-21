//! Lock-free, zero-allocation 800 Hz control tick engine (`sp2-core::engine`).
//!
//! Replaces the scattered state across `host/session/host.py`, `host/served/realrun.py`,
//! and `host/machine/realmachine.py` with one deterministic `step()` function.

use crate::LEGS;
use crate::clock::ClockModel;
use crate::kin::{CrankIK, LashIK, ZERO_POSE, wrap};
use crate::safety::turnjump::{Relabel, TurnJudge, V_MAX_RAD_S};
use crate::safety::{AccelGuard, GuardTrip, SourceLabel, SourceSwitch, check_jump};
use crate::tag_grid::{A_G, a_cap_at, filter_spacing_window};
use crate::wire::{BoardState, QOK_ALL};

use super::gyro::{GyroAlarm, ImuFeed};
use super::modes::{ControlMode, EngineCmd, ModeKind, PoseFilter, TrajectoryStore};
use super::state::{
    Abandon, Abandoned, EncoderReading, FW_USB_QUIET_S, MachineState, SetpointHistory,
    StatusSnapshot, solve_fk_seeded,
};
pub use super::state::{TickInput, TickOutput};
use super::trim::TrimState;
use super::tube::{Tube, TubeExit};

/// A commanded crank slower than this (deg/s) is at rest: a Hold needs no brake (`host/session/brake.py` STILL).
const STILL_DEG_S: f64 = 0.05;

pub struct ControlEngine {
    pub ik: CrankIK,
    pub lash: Option<LashIK>,
    pub rate_hz: f64,
    pub clock: ClockModel,
    pub enc: EncoderReading,
    pub history: SetpointHistory,
    pub traj: TrajectoryStore,
    pub state: MachineState,
    pub mode: ControlMode,
    pub setpoint: [f64; LEGS],
    pub q: [f64; LEGS],
    /// The last tick's raw (pre-trim) crank angles and their time, and the velocity between the last two:
    /// what a Hold during a trajectory brakes from (`enter_crank_brake`, #1684).
    last_raw_q: [f64; LEGS],
    last_raw_t: f64,
    raw_vel: [f64; LEGS],
    pub trim: TrimState,
    fk_guess: [f64; LEGS],
    far_t: f64,
    /// Loop-clock time of the last observed tick (NaN before the first); see `observe_clock`.
    last_t: f64,
    /// The spacing of the last tick's tag from the one before it (NaN before a second tick): what the pose filter steps at, the board reading its
    /// velocity over the tags' spacing.
    tag_dt: f64,
    /// The protocol time (tag) of the last tick that had one (NaN before the first).
    last_tag_t: f64,
    /// Whether the tick at `last_t` was a stall (what `observe_clock` returned for it).
    last_stalled: bool,
    /// Set by a host stall and held until a status newer than the stall's is fed: follow-truth re-seats to the last
    /// measured sample, unextrapolated, until then.
    sample_reseat: bool,
    /// Sequence number of the last status fed to the encoder.
    fed_seq: Option<u16>,
    prev_board: Option<BoardState>,
    was_on: bool,
    lost_pose: bool,
    unreachable: bool,
    halting: bool,
    tripped: Option<GuardTrip>,
    trips: u64,
    /// The last motion `invalidate_motion` abandoned (#1525); `abandons` counts them.
    abandoned: Option<Abandoned>,
    resynced: u64,
    last_sent: Option<([f64; LEGS], f64)>,
    accel: AccelGuard,
    switch: SourceSwitch,
    pose_filter: PoseFilter,
    /// The chain of certified stream targets the pose filter moves along, and what is counted on it (`tube.rs`, #1539).
    tube: Tube,
    /// Where the last excursion of the filter from that chain began.
    tube_exit: Option<TubeExit>,
    stream_expired: bool,
    /// The turn judge (`safety::turnjump`) and the sequence number of the last STATUS frame it judged.
    turns: TurnJudge,
    judged_seq: Option<u16>,
    /// The first driven relabel `judge_arrival` judged since the last tick: the tick's `step` trips on it.
    pending_relabel: Option<Relabel>,
    /// Each leg's whole-turn relabels the turn judge found, in every board state, since the engine was made (#1507): the host's
    /// continuity keeper stops following a leg's reads once its count moves (host/safety/lastpose.py), as it does on the Python
    /// runner's count (host/link/linkcore.py `jumps`). Only the driven ones trip; the others are counted here and nowhere else.
    relabels: [u32; LEGS],
    /// Motions `invalidate_motion` abandoned (a stall, a link interruption or an unplaceable tick while not holding), since the engine was
    /// made (#1325): the host sees a trajectory or stream cut short without reading the mode around it.
    abandons: u64,
    /// The moving-gyro alarm (`gyro.rs`, #1617).
    gyro: GyroAlarm,
}

impl ControlEngine {
    pub fn new(
        ik: CrankIK,
        lash: Option<LashIK>,
        rate_hz: f64,
        rise: f64,
        rebase: f64,
        traj_capacity: usize,
    ) -> Self {
        let rate_hz = if rate_hz.is_finite() && rate_hz > 0.0 {
            rate_hz
        } else {
            crate::HOST_HZ
        };
        let (q0, _) = ik.reach(&ZERO_POSE, None, None);
        Self {
            ik,
            lash,
            rate_hz,
            clock: ClockModel::new(rise, rebase),
            enc: EncoderReading::new(),
            history: SetpointHistory::new(),
            traj: TrajectoryStore::with_capacity(traj_capacity),
            state: MachineState::Disconnected,
            mode: ControlMode::Hold { pose: ZERO_POSE },
            setpoint: ZERO_POSE,
            q: q0,
            last_raw_q: q0,
            last_raw_t: f64::NAN,
            raw_vel: [0.0; LEGS],
            trim: TrimState::new(rate_hz),
            fk_guess: ZERO_POSE,
            far_t: f64::NEG_INFINITY,
            last_t: f64::NAN,
            tag_dt: f64::NAN,
            last_tag_t: f64::NAN,
            last_stalled: false,
            sample_reseat: false,
            fed_seq: None,
            prev_board: None,
            was_on: false,
            lost_pose: false,
            unreachable: false,
            halting: false,
            tripped: None,
            trips: 0,
            abandoned: None,
            resynced: 0,
            last_sent: None,
            accel: AccelGuard::new(),
            switch: SourceSwitch::new(rate_hz),
            pose_filter: {
                let (least, greatest) = filter_spacing_window(rate_hz);
                PoseFilter::with_spacing_window(least, greatest)
            },
            tube: Tube::new(),
            tube_exit: None,
            stream_expired: false,
            turns: TurnJudge::new(),
            judged_seq: None,
            pending_relabel: None,
            relabels: [0; LEGS],
            abandons: 0,
            gyro: GyroAlarm::new(rise, rebase),
        }
    }

    /// An IMU line from the serial thread (`gyro.rs`).
    pub fn feed_imu(&mut self, feed: ImuFeed) {
        self.gyro.feed(feed, self.was_on);
    }

    /// Invalidate work derived from a link that can no longer establish the board's pose, or from a host stall. A trajectory or a stream in
    /// hand is counted as abandoned, with `cause` (`abandons`, `abandoned`: the daemon tells the host, #1525); a hold is not.
    pub fn invalidate_motion(&mut self, cause: Abandon) {
        let mode = self.mode.kind();
        if mode != ModeKind::Hold {
            let traj_id = match self.mode {
                ControlMode::Trajectory { id, .. } => Some(id),
                _ => None,
            };
            self.abandons += 1;
            self.abandoned = Some(Abandoned {
                cause,
                mode,
                traj_id,
            });
        }
        self.apply_cmd(EngineCmd::Stop);
        self.traj.discard();
        self.was_on = false;
        self.last_sent = None;
        self.accel.reset();
        self.switch.reset();
    }

    pub fn apply_cmd(&mut self, cmd: EngineCmd) -> bool {
        match cmd {
            EngineCmd::Stop => {
                self.trim.frozen = true;
                self.brake_or_hold();
                true
            }
            EngineCmd::Hold => {
                self.brake_or_hold();
                true
            }
            EngineCmd::StartTrajectory { start_t } => {
                // `trajectory_starts_at_command` is also what keeps a first point at the
                // stale setpoint from stepping the command while the held cranks have no
                // pose (`held_without_pose`): the gap is the brake tail, past the tolerance.
                if !self.state.allows_motion_command()
                    || self.traj.is_empty()
                    || self.lost_pose
                    || !start_t.is_finite()
                    || matches!(self.mode, ControlMode::CrankBrake { .. })
                    || !self.commanded_at_rest()
                    || !self.trajectory_starts_at_command()
                {
                    return false;
                }
                self.trim.frozen = false;
                self.stream_expired = false;
                self.mode = ControlMode::Trajectory {
                    start_t,
                    dt: self.traj.dt(),
                    len: self.traj.len(),
                    id: self.traj.id(),
                };
                true
            }
            EngineCmd::SetPoseTarget { pose, expires_at } => {
                // The filter and tube seed from `setpoint`, which is stale while the held
                // cranks have no pose: the first command would step by the difference.
                if !self.state.allows_motion_command()
                    || self.lost_pose
                    || !expires_at.is_finite()
                    || !pose.iter().all(|v| v.is_finite())
                    || matches!(self.mode, ControlMode::CrankBrake { .. })
                    || self.held_without_pose()
                {
                    return false;
                }
                self.trim.frozen = false;
                self.stream_expired = false;
                if !matches!(
                    self.mode,
                    ControlMode::PoseStream { .. } | ControlMode::PoseBrake
                ) {
                    self.pose_filter.reset(self.setpoint);
                    self.tube.reset(&self.setpoint);
                }
                self.mode = ControlMode::PoseStream {
                    target: pose,
                    expires_at,
                };
                true
            }
            EngineCmd::SetCalZero(cal) => {
                if let Some(c) = cal
                    && !c.iter().all(|v| v.is_finite())
                {
                    return false;
                }
                self.trim.cal = cal;
                true
            }
        }
    }

    /// Whether the held cranks have no platform pose: in `CrankHold` the last tick's FK
    /// failed, so `setpoint` is the last solvable pose, not the pose of the held `q`.
    pub fn held_without_pose(&self) -> bool {
        matches!(self.mode, ControlMode::CrankHold { .. }) && self.unreachable
    }

    /// Whether the measured cranks currently place nowhere (`follow_truth`'s FK failed): pose commands
    /// are refused while this holds, and the daemon's refusal replies name it.
    pub fn lost_pose(&self) -> bool {
        self.lost_pose
    }

    /// Whether the velocity the last tick commanded is small enough that a rest-start plan's first
    /// tick discarding it reads at most `A_G` on every leg (`|v|/DT <= A_G`): what a start from a
    /// moving stream or trajectory must satisfy besides position continuity, or the discard itself
    /// steps the sent command by `v*DT` in one tick.
    pub fn commanded_at_rest(&self) -> bool {
        let v_max = A_G.to_radians() / self.rate_hz;
        self.raw_vel.iter().all(|v| v.abs() <= v_max)
    }

    /// The cranks the last tick sent (raw `q` less the live trim): what a new command must
    /// continue from, and what the measured cranks of a resting machine agree with.
    fn sent_cranks_now(&self) -> [f64; LEGS] {
        match self.trim.cur {
            Some(cur) => core::array::from_fn(|i| self.q[i] - cur[i]),
            None => self.q,
        }
    }

    /// Whether the staged trajectory's first point continues the cranks last sent: its IK,
    /// less the live trim the first tick will send it under, within one tick's accel-guard
    /// step (`A_G` over `DT`-squared) of them on every leg. A first point farther away steps
    /// the sent command by the gap in one tick. The host plans from its own pose estimate,
    /// but only this check sees the command the brake actually left behind.
    pub fn trajectory_starts_at_command(&self) -> bool {
        if self.traj.is_empty() {
            return false;
        }
        let (pose0, _) = self.traj.eval(0.0);
        let Ok(q_first) = self.ik.solve(&pose0, Some(&self.q), None) else {
            return false;
        };
        let sent = self.sent_cranks_now();
        let first_sent: [f64; LEGS] = match self.trim.cur {
            Some(cur) => core::array::from_fn(|i| q_first[i] - cur[i]),
            None => q_first,
        };
        let tol = A_G.to_radians() / (self.rate_hz * self.rate_hz);
        (0..LEGS).all(|i| wrap(first_sent[i] - sent[i]).abs() <= tol)
    }

    /// The mode a Hold/Stop leaves the engine in: a moving stream brakes through its filter, a moving
    /// trajectory brakes in crank space (#1684: freezing its setpoint read v/dt on the accel guard), anything
    /// at rest holds where it stands. While it brakes, `apply_cmd` refuses a new motion: taking it would
    /// discard the brake's velocity in one tick, the same reading.
    fn brake_or_hold(&mut self) {
        if matches!(
            self.mode,
            ControlMode::PoseStream { .. } | ControlMode::PoseBrake
        ) && self.pose_filter.is_moving()
        {
            self.mode = ControlMode::PoseBrake;
        } else if matches!(
            self.mode,
            ControlMode::Trajectory { .. } | ControlMode::CrankBrake { .. }
        ) && self.enter_crank_brake()
        {
            // `enter_crank_brake` set the mode.
        } else if matches!(self.mode, ControlMode::CrankHold { .. }) {
            // Already holding the brake's final cranks exactly; a Hold{setpoint} here
            // would re-solve IK and step by the round-trip residual.
        } else {
            self.mode = ControlMode::Hold {
                pose: self.setpoint,
            };
        }
        self.stream_expired = false;
    }

    /// Enters `CrankBrake` from the last tick's raw crank velocity, decelerating at the spacing-ratio cap so
    /// the board's reading of the brake stays under `A_G` at any spacing in the window (`tag_grid`). At rest
    /// (or with no tick to measure a velocity from) there is nothing to brake. Each leg's velocity is
    /// clamped to the crank ceiling `V_MAX_RAD_S` first: `raw_vel` averages over the last gap, so an
    /// encoder jump measured across a short gap reads far past any speed a trajectory can command, and
    /// unclamped it would stretch the brake far past the motion it stops.
    fn enter_crank_brake(&mut self) -> bool {
        let v0: [f64; LEGS] =
            core::array::from_fn(|i| self.raw_vel[i].clamp(-V_MAX_RAD_S, V_MAX_RAD_S));
        let vmax_deg = v0.iter().map(|v| v.abs().to_degrees()).fold(0.0, f64::max);
        if !vmax_deg.is_finite() || vmax_deg <= STILL_DEG_S || !self.last_raw_t.is_finite() {
            return false;
        }
        let cap = a_cap_at(self.pose_filter.rho_max()).min(A_G);
        self.mode = ControlMode::CrankBrake {
            q0: self.last_raw_q,
            v0,
            t0: self.last_raw_t,
            dur: vmax_deg / cap,
        };
        true
    }

    /// Re-seats the active mode after a trim drop (`trim.rs` cleared `cur` and `cal` with the
    /// check `FK(sent + target)` failing): the dropped offset is folded into what the mode
    /// commands next, so the next tick sends what the drop tick sent instead of stepping by
    /// `|cur|`. `cal` stays cleared (the host re-sends `SetCalZero` to re-trim; the ramp makes
    /// that continuous). A trajectory's samples are poses, so no crank offset can fold into
    /// them: there the trim freezes at the dropped value instead of dropping. A stream whose
    /// sent cranks have no pose freezes the same way.
    fn reseat_after_trim_drop(&mut self, t: f64, sent: [f64; LEGS], cur: [f64; LEGS]) {
        match self.mode {
            ControlMode::CrankHold { .. } => {
                self.mode = ControlMode::CrankHold { q: sent };
            }
            ControlMode::CrankBrake { q0, v0, t0, dur } => {
                let q0: [f64; LEGS] = core::array::from_fn(|i| q0[i] - cur[i]);
                self.mode = ControlMode::CrankBrake { q0, v0, t0, dur };
            }
            ControlMode::Trajectory { .. } => self.freeze_trim_at(cur, sent),
            ControlMode::PoseStream { .. } | ControlMode::PoseBrake => {
                match self.solve_fk(t, &sent) {
                    Some(p) => {
                        self.setpoint = p;
                        // Keep the filter's velocity: re-seating x alone keeps the sent
                        // command's velocity, and the verified plan was made for the old x.
                        self.pose_filter.x = p;
                        self.pose_filter.plan_tgt = None;
                        self.tube.reset(&p);
                    }
                    None => self.freeze_trim_at(cur, sent),
                }
            }
            ControlMode::Hold { .. } => match self.solve_fk(t, &sent) {
                Some(p) => {
                    self.setpoint = p;
                    self.mode = ControlMode::Hold { pose: p };
                }
                None => {
                    self.mode = ControlMode::CrankHold { q: sent };
                }
            },
        }
    }

    /// Undoes a trim drop by freezing the trim at the dropped value: the sent command keeps
    /// subtracting the same `cur`, so it does not step, and the ramp resumes smoothly when the
    /// next motion command clears `frozen`. `q` goes back to the raw cranks (`sent + cur`):
    /// the drop tick left it in sent space, and `sent_cranks_now` would subtract `cur` twice
    /// in the intake window before the next tick overwrites it.
    fn freeze_trim_at(&mut self, cur: [f64; LEGS], sent: [f64; LEGS]) {
        self.q = core::array::from_fn(|i| sent[i] + cur[i]);
        self.trim.cur = Some(cur);
        self.trim.vel = None;
        self.trim.frozen = true;
        self.trim.dropped = self.trim.dropped.saturating_sub(1);
    }

    /// Forgets the raw-velocity tracker: the next finite tick re-seeds it instead of averaging a
    /// velocity across the gap or jump that interrupted the tick stream.
    fn reset_raw_tracker(&mut self) {
        self.raw_vel = [0.0; LEGS];
        self.last_raw_t = f64::NAN;
    }

    pub fn is_trim_frozen(&self) -> bool {
        self.trim.frozen
    }

    pub fn step(&mut self, input: TickInput) -> TickOutput {
        let t = input.t;
        let link_t = input.link_t;
        let board = input.status.map(|s| s.board_state);
        let qok = input.status.map_or(0, |s| s.qok);

        // Host stall (see `observe_clock`). The daemon observes this tick in its intake first; observing it again
        // is a no-op.
        let stalled = self.observe_clock(link_t);

        // The turn judge sees every STATUS frame in arrival order: the daemon judges each frame it drains before this
        // tick (`judge_arrival`), and a frame that reaches `step` alone is judged here (a judged frame is skipped). A
        // whole-turn relabel with the drives on is a trip: the drives stop, and the host doubts the pose (#1282). The
        // first cause latches: while an earlier trip holds the drives off, a relabel is no new trip and keeps the cause,
        // but it still re-sends the power stop. When the board goes Off, `halting` clears but the latch stays until
        // the next driven tick (the first on-tick after an Enable); that tick's drives are set after this judge, so a relabel on it must trip.
        let latest = self.judge_turns(input.status).filter(|r| r.driven);
        let relabel = self.pending_relabel.take().or(latest);
        let relabeled = relabel.is_some();
        if let Some(r) = relabel
            && (self.tripped.is_none() || !self.halting)
        {
            self.trip_on(GuardTrip::TurnRelabel {
                legs: r.legs,
                was_deg: r.was_rad.map(f64::to_degrees),
            });
        }

        if input.emergency_stop {
            self.reset_raw_tracker();
            self.trim.frozen = true;
            self.mode = ControlMode::Hold {
                pose: self.setpoint,
            };
            self.halting = true;
            self.was_on = false;
            self.prev_board = board;
            self.last_sent = None;
            self.accel.reset();
            self.switch.reset();
            self.gyro.disarm();
            self.state = MachineState::Stopped;
            return self.output(None, true, input.status);
        }

        // A non-finite protocol clock is a fault in the clock, not a tick. It trips with `NonFiniteClock` as every other trip
        // does (`trip_on`: the acceleration guard is reset and the engine holds its last command, so the hold cannot reverse
        // toward the measured pose and trip the guard), with the drives on: nothing is driven or fed until the board goes
        // off and the trip clears. The first cause latches, as a relabel does. Pinned by
        // `a_non_finite_tick_halts_on_a_clock_fault_and_holds_the_last_command` (sp2-core/tests/host_stall_reseat.rs).
        // A non-finite link time (the host's clock file unreadable, #1371) is not a tick either, but no fault: it is the
        // emulator's clock file, and it recovers when the file reads again (REAL has no clock file: link time is the
        // wall clock). Nothing is driven or fed on it. It goes the way a host stall goes: a tick the loop cannot place
        // in link time cannot vouch for the board's pose, so `invalidate_motion` abandons the motion in hand and resets
        // the acceleration guard. Without it the next finite tick held the measured pose, which lags the last command,
        // and the reversal tripped the guard (one NaN tick mid-trajectory: an accel trip, latched). Pinned by
        // `a_non_finite_link_time_is_not_a_tick` (sp2-core/tests/engine_link_time.rs) and
        // `a_link_time_nan_mid_trajectory_abandons_it_with_no_trip` (sp2-core/tests/host_stall_reseat.rs).
        if !t.is_finite() {
            self.reset_raw_tracker();
            if self.tripped.is_none() || !self.halting {
                self.trip_on(GuardTrip::NonFiniteClock);
            }
        } else if !link_t.is_finite() {
            // Before `invalidate_motion`: its Stop must not brake from a velocity measured
            // before the gap either.
            self.reset_raw_tracker();
            self.invalidate_motion(Abandon::LinkClockUnreadable);
        }
        if !t.is_finite() || !link_t.is_finite() {
            self.was_on = false;
            self.prev_board = board;
            self.state = MachineState::from_board(input.link_up, board, qok, self.halting);
            return self.output(None, relabeled, input.status);
        }

        // The spacing of this tick's tag from the last tick's: protocol time, what the board differences (`last_t` is link time).
        self.tag_dt = t - self.last_tag_t;
        self.last_tag_t = t;

        if let Some(st) = input.status {
            let off = st.off_s.is_finite().then_some(st.off_s);
            self.clock.sample(link_t, st.now_s, off);
        }

        let is_on = input.link_up && board == Some(BoardState::On) && qok == QOK_ALL;
        let was_on = self.was_on;
        self.prev_board = board;

        // A relabel with the drives on stops them on this tick, a new trip or not: the output carries the power stop.
        if relabeled {
            self.reset_raw_tracker();
            self.was_on = false;
            self.state = MachineState::from_board(input.link_up, board, qok, self.halting);
            return self.output(None, true, input.status);
        }

        if self.halting {
            if input.link_up && matches!(board, Some(bs) if bs != BoardState::On) {
                self.halting = false;
            } else {
                self.was_on = false;
                self.state = if !input.link_up {
                    MachineState::Disconnected
                } else {
                    MachineState::Stopped
                };
                return self.output(None, false, input.status);
            }
        }

        self.trim.update(
            t,
            is_on && was_on,
            self.lost_pose,
            &self.setpoint,
            self.lash.as_ref(),
        );

        if let Some(st) = input.status {
            if self.fed_seq != Some(st.seq) {
                self.fed_seq = Some(st.seq);
                // A newer sample ends the stall's re-seat. The stall tick keeps it, so its own sample is not
                // extrapolated.
                if !stalled {
                    self.sample_reseat = false;
                }
            }
            let mut q_host = st.q_rad;
            if let Some(trim) = self.trim.cur {
                for i in 0..LEGS {
                    q_host[i] += trim[i];
                }
            }
            self.enc.update(&st.t_s, &q_host);
            if !stalled {
                let read_t = st.t_s.map(|t| self.clock.host(t));
                let frame = self.trim.frame();
                self.gyro.frame(&frame);
                let crank: [f64; LEGS] = core::array::from_fn(|i| st.q_rad[i] + frame[i]);
                self.gyro.reads(&read_t, &crank);
            }
        }

        let (raw_q, is_mode_path) = if !is_on || !was_on || self.lost_pose {
            (self.follow_truth(t, link_t, is_on, was_on), false)
        } else {
            (self.step_mode(t, link_t), true)
        };
        if self.last_raw_t.is_finite() && t > self.last_raw_t {
            let dt_raw = t - self.last_raw_t;
            if dt_raw.is_finite() && dt_raw > 0.0 {
                self.raw_vel = core::array::from_fn(|i| (raw_q[i] - self.last_raw_q[i]) / dt_raw);
            }
        }
        self.last_raw_q = raw_q;
        self.last_raw_t = t;

        self.history.push(t, self.setpoint);
        let dropped_cur = self.trim.cur;
        let (q_kept, dropped) =
            self.trim
                .apply(&self.ik, raw_q, &self.setpoint, is_on, self.lost_pose);
        if dropped {
            self.q = q_kept;
            if let Some(cur) = dropped_cur {
                self.reseat_after_trim_drop(t, q_kept, cur);
            }
        }
        let q_cont = self.switch.step(
            q_kept,
            SourceLabel {
                is_mode: is_mode_path,
                pose_known: !self.lost_pose,
            },
            was_on && is_on,
            t,
        );

        let mut send_q = None;
        let mut power_stop = false;
        let gyro_trip = self.gyro.advance(&self.ik, link_t, is_on);

        if is_on {
            if self.last_sent.is_none() {
                self.tripped = None;
            }
            let reads = input.status.map_or([f64::NAN; LEGS], |s| s.q_rad);
            let last_ref = self.last_sent.as_ref().map(|(q, ts)| (q, *ts));
            let verdict = match gyro_trip {
                Some(g) => Err(GuardTrip::GyroResidual {
                    resid_deg: g.resid_deg,
                }),
                None => check_jump(&q_cont, last_ref, &reads, t, self.rate_hz)
                    .and_then(|()| self.accel.push(t, &q_cont)),
            };
            match verdict {
                Ok(()) => {
                    self.last_sent = Some((q_cont, t));
                    send_q = Some(q_cont);
                }
                Err(trip) => {
                    self.trip_on(trip);
                    power_stop = true;
                }
            }
        } else if board != Some(BoardState::On) {
            self.last_sent = None;
            self.accel.reset();
        }

        self.was_on = is_on && !self.halting;
        self.state = MachineState::from_board(input.link_up, board, qok, self.halting);
        self.output(send_q, power_stop, input.status)
    }

    /// Judges a STATUS frame as it arrives, before the tick that drains it. A tick can drain several frames: each is
    /// judged here in arrival order, and the first driven relabel waits for that tick's `step` to trip on it (#1282).
    pub fn judge_arrival(&mut self, st: &StatusSnapshot) {
        let judged = self.judge_turns(Some(*st)).filter(|r| r.driven);
        self.pending_relabel = self.pending_relabel.or(judged);
    }

    /// The turn judge on a STATUS frame it has not judged yet: `None` without a frame, or for the frame already judged.
    fn judge_turns(&mut self, status: Option<StatusSnapshot>) -> Option<Relabel> {
        let st = status?;
        if self.judged_seq == Some(st.seq) {
            return None;
        }
        self.judged_seq = Some(st.seq);
        let relabel = self.turns.frame(
            st.seq,
            st.board_state == BoardState::On,
            st.qok,
            &st.q_rad,
            &st.t_s,
        );
        // Every relabel is counted, driven or not: with the drives off nothing trips, and the count is the host's only word of it (#1507).
        if let Some(r) = relabel {
            for (i, n) in self.relabels.iter_mut().enumerate() {
                *n = n.wrapping_add(u32::from(r.legs >> i & 1));
            }
        }
        relabel
    }

    /// A guard trip: the drives stop (`halting`), the trip is latched for telemetry, and the motion in hand is dropped.
    fn trip_on(&mut self, trip: GuardTrip) {
        self.gyro.disarm();
        self.tripped = Some(trip);
        self.trips += 1;
        self.halting = true;
        self.last_sent = None;
        self.accel.reset();
        self.switch.reset();
        self.mode = ControlMode::Hold {
            pose: self.setpoint,
        };
    }

    fn output(
        &self,
        send_q: Option<[f64; LEGS]>,
        power_stop: bool,
        status: Option<StatusSnapshot>,
    ) -> TickOutput {
        TickOutput {
            send_q,
            power_stop,
            state: self.state,
            mode_kind: self.mode.kind(),
            pose: self.setpoint,
            q_cmd: self.q,
            q_read: status.map_or([f64::NAN; LEGS], |s| s.q_rad),
            unreachable: self.unreachable,
            lost_pose: self.lost_pose,
            stream_expired: self.stream_expired,
            tripped: self.tripped,
            resynced: self.resynced,
            trips: self.trips,
            abandoned: self.abandoned,
            tube_exits: self.tube.exits(),
            tube_streaks: self.tube.streaks(),
            tube_exit: self.tube_exit,
            tube_overflow: self.tube.overflow(),
            spacing_violations: self.pose_filter.spacing_violations(),
            relabels: self.relabels,
            crank_shortfalls: self.pose_filter.crank_shortfalls(),
            crank_unverified: self.pose_filter.crank_unverified(),
            crank_budget_out: self.pose_filter.crank_budget_out(),
            abandons: self.abandons,
            gyro_resid_deg: self.gyro.resid_deg(),
            gyro_state: self.gyro.state(),
            gyro_blinds: self.gyro.blinds(),
            gyro_blind: self.gyro.last_blind(),
        }
    }

    /// Observes this tick's loop time (`TickInput::t`) and reports whether it is a host stall: at least
    /// `FW_USB_QUIET_S` since the previous finite tick. A stall abandons motion (`invalidate_motion`) and re-seats to
    /// the last measured sample. An idle stall also discards a loaded, not-started trajectory: a host that was away
    /// cannot vouch for the board's pose, the same rule as a link loss. A non-finite tick is not observed. A tick
    /// observed again answers the same way without invalidating twice, so `intake` and `step` may both observe it.
    pub fn observe_clock(&mut self, t: f64) -> bool {
        if !t.is_finite() {
            return false;
        }
        if t == self.last_t {
            return self.last_stalled;
        }
        let stalled = self.last_t.is_finite() && t - self.last_t >= FW_USB_QUIET_S;
        self.last_t = t;
        self.last_stalled = stalled;
        if stalled {
            self.invalidate_motion(Abandon::HostStall);
            self.sample_reseat = true;
        }
        stalled
    }

    fn follow_truth(&mut self, t: f64, link_t: f64, is_on: bool, was_on: bool) -> [f64; LEGS] {
        let now_q = if self.sample_reseat {
            self.enc.last_measured()
        } else {
            self.enc.at(self.clock.local(link_t))
        };
        match self.solve_fk(t, &now_q) {
            Some(pose) => {
                self.lost_pose = false;
                self.unreachable = false;
                self.q = now_q;
                self.setpoint = pose;
                if is_on {
                    self.mode = ControlMode::Hold { pose };
                    self.resynced += 1;
                }
                now_q
            }
            None => {
                if !self.lost_pose || !was_on || !is_on || !self.q.iter().all(|v| v.is_finite()) {
                    self.q = now_q;
                }
                self.lost_pose = true;
                self.q
            }
        }
    }

    /// The span the pose filter steps this tick: the spacing of the tick's tag from the one before (what the board reads the filter's
    /// velocity over), or one period before there is a tick to measure it from.
    fn filter_dt(&self) -> f64 {
        if self.tag_dt.is_finite() && self.tag_dt > 0.0 {
            self.tag_dt
        } else {
            1.0 / self.rate_hz
        }
    }

    fn step_mode(&mut self, t: f64, link_t: f64) -> [f64; LEGS] {
        match self.mode {
            ControlMode::Hold { pose } => {
                self.pose_filter.note_spacing(self.filter_dt());
                self.command_pose(pose)
            }
            ControlMode::Trajectory { start_t, .. } => {
                self.pose_filter.note_spacing(self.filter_dt());
                let (pose, done) = self.traj.eval(t - start_t);
                if done {
                    self.mode = ControlMode::Hold { pose };
                }
                self.command_pose(pose)
            }
            ControlMode::PoseBrake => self.brake_pose_stream(),
            ControlMode::CrankBrake { q0, v0, t0, dur } => self.brake_crank(t, q0, v0, t0, dur),
            ControlMode::CrankHold { q } => {
                self.pose_filter.note_spacing(self.filter_dt());
                self.q = q;
                match self.solve_fk(t, &q) {
                    Some(p) => {
                        self.setpoint = p;
                        self.unreachable = false;
                    }
                    None => {
                        self.unreachable = true;
                    }
                }
                q
            }
            ControlMode::PoseStream { target, expires_at } => {
                if !expires_at.is_finite() || link_t > expires_at {
                    self.stream_expired = true;
                    self.brake_pose_stream()
                } else {
                    // the filter is aimed along the chain of certified targets, not at the latest of them (`Tube::aim`)
                    let aim = self.tube.aim(&self.pose_filter, self.filter_dt(), &target);
                    let pose = self.pose_filter.step_with(&aim, self.filter_dt(), &self.ik);
                    let q = self.command_pose(pose);
                    if self.unreachable {
                        self.pose_filter.reset(self.setpoint);
                        self.tube.reset(&self.setpoint);
                    }
                    let commanded = self.setpoint;
                    self.observe_tube(&commanded);
                    q
                }
            }
        }
    }

    /// One tick of `CrankBrake`: the quadratic from `q0` at `t0` along `v0` decelerating to rest over `dur`
    /// (each leg's deceleration is its share of the cap, `enter_crank_brake`), then `CrankHold` at the
    /// final cranks. The brake is defined in crank space: `q_brake` is commanded every tick whether or
    /// not FK can place it — FK only maintains the pose bookkeeping (`setpoint`, `unreachable`) when it
    /// succeeds, so an unsolvable tail cannot freeze the command mid-brake.
    fn brake_crank(
        &mut self,
        t: f64,
        q0: [f64; LEGS],
        v0: [f64; LEGS],
        t0: f64,
        dur: f64,
    ) -> [f64; LEGS] {
        self.pose_filter.note_spacing(self.filter_dt());
        let s = (t - t0).clamp(0.0, dur);
        let q_brake: [f64; LEGS] =
            core::array::from_fn(|i| q0[i] + v0[i] * (s - s * s / (2.0 * dur)));
        self.q = q_brake;
        match self.solve_fk(t, &q_brake) {
            Some(p) => {
                self.setpoint = p;
                self.unreachable = false;
            }
            None => {
                self.unreachable = true;
            }
        }
        if t - t0 >= dur {
            self.mode = ControlMode::CrankHold { q: q_brake };
        }
        q_brake
    }

    fn brake_pose_stream(&mut self) -> [f64; LEGS] {
        let (pose, stopped) = self.pose_filter.brake_with(self.filter_dt(), &self.ik);
        let q = self.command_pose(pose);
        if self.unreachable {
            self.pose_filter.reset(self.setpoint);
            self.tube.reset(&self.setpoint);
        }
        let commanded = self.setpoint;
        self.observe_tube(&commanded);
        if self.unreachable || stopped {
            self.mode = ControlMode::Hold {
                pose: self.setpoint,
            };
        }
        q
    }

    /// Counts the commanded pose (the setpoint: on an unreachable pose, the one still held) against the tube of certified targets
    /// (`Tube::observe`), and keeps where an excursion began.
    fn observe_tube(&mut self, pose: &[f64; LEGS]) {
        if let Some(exit) = self.tube.observe(pose) {
            self.tube_exit = Some(exit);
        }
    }

    fn command_pose(&mut self, pose: [f64; LEGS]) -> [f64; LEGS] {
        let (q, ok) = self.ik.reach(&pose, Some(&self.q), None);
        self.unreachable = !ok.iter().all(|&b| b);
        if !self.unreachable {
            self.q = q;
            self.setpoint = pose;
        }
        self.q
    }

    fn solve_fk(&mut self, t: f64, q: &[f64; LEGS]) -> Option<[f64; LEGS]> {
        solve_fk_seeded(&self.ik, t, q, &mut self.fk_guess, &mut self.far_t)
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod tests {
    use std::f64::consts::TAU;

    use super::*;
    use crate::kin::LegGeom;
    use crate::safety::turnjump::{TURN_RAD, V_MAX_RAD_S};
    use crate::tag_grid::A_G;
    use crate::wire::{DriveState, QOK_ALL};

    const DT: f64 = 1.0 / 800.0;

    fn symmetric_ik() -> CrankIK {
        let center = [0.0, 0.0, 180.0];
        let r_base = 135.0;
        let r_plate = 110.0;
        let crank = 80.0;
        let mut legs = [LegGeom {
            upper: [0.0; 3],
            pivot: [0.0; 3],
            e1: [1.0, 0.0, 0.0],
            e2: [0.0, 0.0, 1.0],
            w: [0.0, 1.0, 0.0],
            c: crank,
            rod: 180.0,
        }; LEGS];
        for (i, slot) in legs.iter_mut().enumerate() {
            let pair = (i / 2) as f64;
            let sign = if i % 2 == 0 { 1.0 } else { -1.0 };
            let base_ang = pair * (TAU / 3.0) + sign * 0.25;
            let plate_ang = pair * (TAU / 3.0) + sign * 0.18;
            let pivot = [r_base * base_ang.cos(), r_base * base_ang.sin(), 0.0];
            let upper = [r_plate * plate_ang.cos(), r_plate * plate_ang.sin(), 180.0];
            let radial = [base_ang.cos(), base_ang.sin(), 0.0];
            let tang = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
            let lower = [
                pivot[0] + crank * tang[0],
                pivot[1] + crank * tang[1],
                pivot[2],
            ];
            let rod = ((upper[0] - lower[0]).powi(2)
                + (upper[1] - lower[1]).powi(2)
                + (upper[2] - lower[2]).powi(2))
            .sqrt();
            *slot = LegGeom {
                upper,
                pivot,
                e1: tang,
                e2: [0.0, 0.0, 1.0],
                w: [radial[0], radial[1], 0.0],
                c: crank,
                rod,
            };
        }
        CrankIK::new(center, legs)
    }

    fn status(seq: u16, state: BoardState, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
        let d = match state {
            BoardState::On => DriveState::On,
            _ => DriveState::Off,
        };
        StatusSnapshot {
            seq,
            board_state: state,
            drives: [d; LEGS],
            clearable: true,
            now_s: t,
            off_s: 0.0,
            t_s: [t; LEGS],
            q_rad: q,
            qok: QOK_ALL,
            tgt: seq,
            ack: seq,
            cfg: 1,
            fw: 1,
            back_mask: None,
        }
    }

    fn tick(
        eng: &mut ControlEngine,
        t: &mut f64,
        seq: &mut u16,
        state: BoardState,
        q_sim: [f64; LEGS],
    ) -> TickOutput {
        *t += DT;
        *seq += 1;
        eng.step(TickInput {
            t: *t,
            link_t: *t,
            link_up: true,
            status: Some(status(*seq, state, *t, q_sim)),
            emergency_stop: false,
        })
    }

    /// Drives off five ticks, then on seven: the engine follows truth, then commands it.
    fn bring_on(eng: &mut ControlEngine, q0: [f64; LEGS]) -> (f64, u16, [f64; LEGS]) {
        let (mut t, mut seq) = (0.0f64, 0u16);
        for _ in 0..5 {
            tick(eng, &mut t, &mut seq, BoardState::Off, q0);
        }
        let mut q_sim = q0;
        for _ in 0..7 {
            let out = tick(eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(out.tripped.is_none(), "bring-on tripped: {:?}", out.tripped);
            q_sim = out.send_q.unwrap();
        }
        (t, seq, q_sim)
    }

    /// The top of the +z reach from the zero pose (binary search on IK solvability).
    fn z_edge(ik: &CrankIK) -> f64 {
        let (mut lo, mut hi) = (0.0f64, 300.0f64);
        for _ in 0..50 {
            let mid = 0.5 * (lo + hi);
            if ik
                .solve(&[0.0, 0.0, mid, 0.0, 0.0, 0.0], None, None)
                .is_ok()
            {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        lo
    }

    /// Puts the engine on with the encoders at `q0`, then clears the sent/accel/switch
    /// state: the state a crafted `CrankBrake` starts from, its first tick judged fresh
    /// against `q0` (a teleport of the encoder feed would judge a relabel instead).
    /// The FK guess is rewound to the zero pose and the far-seed throttle released, so
    /// the brake's FK sees the same stale guess a mid-trajectory brake can have.
    fn on_at(eng: &mut ControlEngine, q0: [f64; LEGS]) -> (f64, u16, [f64; LEGS]) {
        let (t, seq, q_sim) = bring_on(eng, q0);
        eng.q = q0;
        eng.last_sent = None;
        eng.accel.reset();
        eng.switch.reset();
        eng.fk_guess = ZERO_POSE;
        eng.far_t = f64::NEG_INFINITY;
        (t, seq, q_sim)
    }

    /// A brake whose tail leaves the FK-solvable set must command the brake curve every
    /// tick regardless: FK is pose bookkeeping here, and freezing at the first unsolvable
    /// crank drops the commanded speed to zero in one tick (#1684's failure, on the brake).
    #[test]
    fn brake_past_the_fk_edge_keeps_commanding_the_brake_curve() {
        let ik = symmetric_ik();
        let edge = z_edge(&ik);
        let q_edge = ik
            .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let q_m5 = ik
            .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let dq: [f64; LEGS] = core::array::from_fn(|i| q_edge[i] - q_m5[i]);
        // Two 5 mm steps past the edge: outside the FK branch image altogether, so no
        // seed solves it (the premise) — not even the tracked previous pose.
        let q_end: [f64; LEGS] = core::array::from_fn(|i| q_edge[i] + dq[i] * 2.0);
        let (mut guess, mut far) = (ZERO_POSE, f64::NEG_INFINITY);
        assert!(
            solve_fk_seeded(&ik, 0.0, &q_end, &mut guess, &mut far).is_none(),
            "premise: the brake tail must be FK-unsolvable"
        );
        let v0: [f64; LEGS] = core::array::from_fn(|i| dq[i] * 40.0);
        let vmax_deg = v0.iter().map(|v| v.abs()).fold(0.0, f64::max).to_degrees();
        let dur = vmax_deg / 2000.0;
        let q0: [f64; LEGS] = core::array::from_fn(|i| q_end[i] - v0[i] * dur / 2.0);

        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (mut t, mut seq, mut q_sim) = on_at(&mut eng, q0);
        let t0 = t;
        eng.mode = ControlMode::CrankBrake { q0, v0, t0, dur };
        let mut hist: Vec<[f64; LEGS]> = Vec::new();
        let mut unreachable_ticks = 0u32;
        let mut frozen_unreachable = 0u32;
        for k in 0..((dur / DT).ceil() as u32 + 10) {
            let was = hist.last().copied();
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "brake past the FK edge tripped at tick {k}: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            if out.unreachable {
                unreachable_ticks += 1;
                // While the brake still runs the command must keep moving; after it
                // ends, CrankHold rightly repeats the final cranks.
                if t - t0 < dur && was == Some(q_sim) {
                    frozen_unreachable += 1;
                }
            }
            hist.push(q_sim);
        }
        assert!(
            unreachable_ticks > 0,
            "premise: FK never failed during the brake"
        );
        assert_eq!(
            frozen_unreachable, 0,
            "the command froze on an FK-failed brake tick"
        );
        let max_acc = hist
            .windows(3)
            .map(|w| {
                (0..LEGS)
                    .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                    .fold(0.0, f64::max)
                    .to_degrees()
            })
            .fold(0.0, f64::max);
        assert!(
            max_acc < 5000.0,
            "per-tick commanded accel {max_acc:.0} deg/s^2 over the guard"
        );
    }

    /// The brake ends holding its final crank angles bit-for-bit: landing into
    /// `Hold{FK(q)}` and re-solving IK stepped by the FK->IK round-trip residual.
    #[test]
    fn brake_end_holds_the_final_crank_bits() {
        let ik = symmetric_ik();
        let q_end = ik
            .solve(&[0.0, 0.0, 20.0, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let q_15 = ik
            .solve(&[0.0, 0.0, 15.0, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let v0: [f64; LEGS] = core::array::from_fn(|i| (q_end[i] - q_15[i]) * 8.0);
        let dur = 0.08;
        let q0: [f64; LEGS] = core::array::from_fn(|i| q_end[i] - v0[i] * dur / 2.0);

        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (mut t, mut seq, mut q_sim) = on_at(&mut eng, q0);
        let t0 = t;
        eng.mode = ControlMode::CrankBrake { q0, v0, t0, dur };
        let mut sent: Vec<[f64; LEGS]> = Vec::new();
        let mut end_tick = None;
        for k in 0..((dur / DT).ceil() as usize + 6) {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "brake tripped at {k}: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            sent.push(q_sim);
            if end_tick.is_none() && t - t0 >= dur {
                end_tick = Some(sent.len() - 1);
            }
        }
        let end = end_tick.expect("the brake ended within the tick run");
        let q_final = sent[end];
        for (k, q) in sent.iter().enumerate().skip(end + 1) {
            assert!(
                (0..LEGS).all(|i| q[i].to_bits() == q_final[i].to_bits()),
                "tick {k} after the brake end stepped off the final cranks: {q:?} vs {q_final:?}"
            );
        }
    }

    /// A driven relabel stops the tick before the raw-velocity update: the tracker must
    /// be reset there, or the next measured velocity averages across the encoder jump.
    #[test]
    fn a_relabel_resets_the_raw_velocity_tracker() {
        let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 200e-6, 1.0, 16);
        let q_zero = eng.q;
        let (mut t, mut seq, _) = bring_on(&mut eng, q_zero);
        for _ in 0..3 {
            tick(&mut eng, &mut t, &mut seq, BoardState::On, q_zero);
        }
        assert!(eng.last_raw_t.is_finite(), "premise: tracker was live");
        let mut q_jump = q_zero;
        q_jump[0] += TURN_RAD;
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_jump);
        assert!(
            out.tripped.is_some(),
            "premise: the jump must judge a driven relabel and trip"
        );
        assert!(
            eng.last_raw_t.is_nan() && eng.raw_vel == [0.0; LEGS],
            "the relabel tick left a stale raw-velocity tracker behind"
        );
    }

    /// Same reset on the non-finite-time early return.
    #[test]
    fn a_non_finite_tick_resets_the_raw_velocity_tracker() {
        let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 200e-6, 1.0, 16);
        let q_zero = eng.q;
        let (t, seq, _) = bring_on(&mut eng, q_zero);
        assert!(eng.last_raw_t.is_finite(), "premise: tracker was live");
        let out = eng.step(TickInput {
            t: f64::NAN,
            link_t: t,
            link_up: true,
            status: Some(status(seq + 1, BoardState::On, t, q_zero)),
            emergency_stop: false,
        });
        assert!(out.tripped.is_some(), "premise: a non-finite tick trips");
        assert!(
            eng.last_raw_t.is_nan() && eng.raw_vel == [0.0; LEGS],
            "the non-finite tick left a stale raw-velocity tracker behind"
        );
    }

    /// Cranks two 5 mm steps past the +z FK edge: no pose solves them.
    fn past_edge_cranks(ik: &CrankIK) -> [f64; LEGS] {
        let edge = z_edge(ik);
        let q_edge = ik
            .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let q_m5 = ik
            .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        core::array::from_fn(|i| q_edge[i] + (q_edge[i] - q_m5[i]) * 2.0)
    }

    /// Runs a crafted brake from the zero pose's cranks to `q_end` (past the FK edge) to its
    /// `CrankHold` end: the held cranks have no pose, `setpoint` is the last solvable pose.
    fn brake_to_crank_hold_without_pose(
        eng: &mut ControlEngine,
        q_end: [f64; LEGS],
    ) -> (f64, u16, [f64; LEGS]) {
        let q_zero = eng.ik.solve(&ZERO_POSE, None, None).unwrap();
        let disp_deg = (0..LEGS)
            .map(|i| (q_end[i] - q_zero[i]).abs().to_degrees())
            .fold(0.0, f64::max);
        let dur = (2.0 * disp_deg / 2500.0).sqrt();
        let v0: [f64; LEGS] = core::array::from_fn(|i| (q_end[i] - q_zero[i]) * 2.0 / dur);
        assert!(
            v0.iter()
                .map(|v| v.abs().to_degrees() / dur)
                .fold(0.0, f64::max)
                < 4000.0,
            "premise: the crafted brake must itself stay under the guard"
        );
        let (mut t, mut seq, mut q_sim) = on_at(eng, q_zero);
        let t0 = t;
        eng.mode = ControlMode::CrankBrake {
            q0: q_zero,
            v0,
            t0,
            dur,
        };
        for _ in 0..((dur / DT).ceil() as u32 + 5) {
            let out = tick(eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "crafted brake tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            if matches!(eng.mode, ControlMode::CrankHold { .. }) {
                break;
            }
        }
        assert!(
            matches!(eng.mode, ControlMode::CrankHold { .. }) && eng.unreachable,
            "premise: the brake must end holding cranks with no pose"
        );
        (t, seq, q_sim)
    }

    /// Stages a two-sample trajectory through `p0`, `p1` (equal: a still first point).
    fn stage_still_trajectory(eng: &mut ControlEngine, id: u64, p0: [f64; LEGS]) {
        let poses = [p0, p0];
        assert!(
            eng.traj
                .load(id, DT, &poses, &crate::engine::spline_curvature(&poses))
        );
    }

    /// While the held cranks have no platform pose, `setpoint` is a stale pose: a pose
    /// target seeded from it (`tick.rs` `SetPoseTarget`) commands `IK(setpoint)`, a step
    /// from the held cranks. The pose command must be refused instead.
    #[test]
    fn pose_targets_are_refused_while_the_held_crank_has_no_pose() {
        let ik = symmetric_ik();
        let q_end = past_edge_cranks(&ik);
        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (t, _seq, _q) = brake_to_crank_hold_without_pose(&mut eng, q_end);
        assert!(
            !eng.apply_cmd(EngineCmd::SetPoseTarget {
                pose: eng.setpoint,
                expires_at: t + 1.0,
            }),
            "a pose target from cranks with no pose must be refused"
        );
    }

    /// The same stale-setpoint step through a trajectory: a first point at the last
    /// solvable pose is not continuous with the held cranks and must be refused.
    #[test]
    fn trajectories_are_refused_from_held_crank_without_pose_on_a_far_first_point() {
        let ik = symmetric_ik();
        let q_end = past_edge_cranks(&ik);
        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (t, _seq, _q) = brake_to_crank_hold_without_pose(&mut eng, q_end);
        let stale = eng.setpoint;
        let q_stale = eng.ik.solve(&stale, Some(&q_end), None).unwrap();
        assert!(
            (0..LEGS).any(|i| (q_stale[i] - q_end[i]).abs() > 0.05f64.to_radians()),
            "premise: IK(stale setpoint) must be far from the held cranks"
        );
        stage_still_trajectory(&mut eng, 1, stale);
        assert!(
            !eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a trajectory starting at the stale pose must be refused"
        );
    }

    /// The recovery-shaped start stays possible: a trajectory whose first point is the
    /// held cranks' own pose (IK back to the sent cranks) is continuous even though the
    /// engine's seeded FK cannot place those cranks (its far seeds are throttled) — the
    /// host's FK of the measured cranks finds the pose the engine's seeded solve missed.
    #[test]
    fn a_trajectory_starting_at_the_held_crank_pose_is_accepted_without_a_seeded_pose() {
        let ik = symmetric_ik();
        let edge = z_edge(&ik);
        // A pose that is reachable, that the seeded FK finds only through its throttled
        // far seeds, and that the throttled solve misses: searched, not assumed.
        let mut found = None;
        let mut z = edge;
        while z > 0.0 {
            if let Ok(qz) = ik.solve(&[0.0, 0.0, z, 0.0, 0.0, 0.0], None, None) {
                let (mut g1, mut f1) = (ZERO_POSE, 1.0e18);
                let throttled_misses = solve_fk_seeded(&ik, 0.0, &qz, &mut g1, &mut f1).is_none();
                let (mut g2, mut f2) = (ZERO_POSE, f64::NEG_INFINITY);
                let seeded_finds = solve_fk_seeded(&ik, 0.0, &qz, &mut g2, &mut f2).is_some();
                if throttled_misses && seeded_finds {
                    found = Some(([0.0, 0.0, z, 0.0, 0.0, 0.0], qz));
                    break;
                }
            }
            z -= 0.25;
        }
        let (pose_star, q_star) = found.expect("a seeded-only-missed pose below the edge");
        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (mut t, mut seq, mut q_sim) = on_at(&mut eng, q_star);
        eng.mode = ControlMode::CrankHold { q: q_star };
        eng.far_t = t;
        for _ in 0..2 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "hold tick tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
        }
        assert!(
            eng.unreachable,
            "premise: the throttled seeded FK must miss the held cranks"
        );
        stage_still_trajectory(&mut eng, 7, pose_star);
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a first point at the held cranks' pose must be accepted"
        );
        for _ in 0..3 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "recovery tick tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            assert!(
                (0..LEGS).all(|i| q_sim[i].to_bits() == q_star[i].to_bits()),
                "the accepted start stepped off the held cranks"
            );
        }
    }

    /// A trajectory's first point must continue the command already sent, whatever the
    /// mode: starting one elsewhere steps the sent cranks by the gap in one tick.
    #[test]
    fn a_trajectory_must_start_at_the_commanded_cranks() {
        let ik = symmetric_ik();
        let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (t, _seq, _q) = bring_on(&mut eng, q_zero);
        stage_still_trajectory(&mut eng, 1, [0.0, 0.0, 20.0, 0.0, 0.0, 0.0]);
        assert!(
            !eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a first point away from the commanded cranks must be refused"
        );
        stage_still_trajectory(&mut eng, 2, ZERO_POSE);
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a first point at the commanded cranks must be accepted"
        );
    }

    /// With a live trim the sent cranks are the raw cranks less the trim, and the first
    /// trajectory tick sends its first point less the same trim: continuity is judged in
    /// sent cranks, so a first point at the held pose is accepted (and a far one still
    /// refused) while the trim is live — the emulated machine's every move.
    #[test]
    fn a_trajectory_must_start_at_the_sent_cranks_when_the_trim_is_live() {
        let ik = symmetric_ik();
        let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
        let cur: [f64; LEGS] = [0.1f64.to_radians(); LEGS];
        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
        eng.trim.cur = Some(cur);
        eng.trim.cal = Some(cur);
        eng.last_sent = None;
        eng.accel.reset();
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "setup tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        let sent: [f64; LEGS] = core::array::from_fn(|i| q_zero[i] - cur[i]);
        assert_eq!(
            q_sim, sent,
            "premise: the held tick sends the trimmed cranks"
        );
        stage_still_trajectory(&mut eng, 1, [0.0, 0.0, 20.0, 0.0, 0.0, 0.0]);
        assert!(
            !eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a far first point must still be refused with the trim live"
        );
        stage_still_trajectory(&mut eng, 2, ZERO_POSE);
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a first point at the held pose must be accepted with the trim live"
        );
        for _ in 0..3 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "start tick tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            assert_eq!(
                q_sim, sent,
                "the accepted start stepped off the sent cranks"
            );
        }
    }

    /// A trim drop must never step the sent command: `trim.rs` drops `cur` when
    /// `FK(sent + target)` fails, and every mode that does not re-seat its target
    /// would send the untrimmed cranks next tick — a step of `|cur|` in one tick.
    /// In `CrankHold` the sent cranks must repeat after the drop.
    #[test]
    fn trim_drop_in_crank_hold_keeps_the_sent_command() {
        use crate::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
        let ik = symmetric_ik();
        let edge = z_edge(&ik);
        let q_edge = ik
            .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let q_m5 = ik
            .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
        let cur0: [f64; LEGS] = [0.1f64.to_radians(); LEGS];
        // A cal whose `sent + target` check lands past the FK edge: the drop's premise.
        let cal_bad: [f64; LEGS] =
            core::array::from_fn(|i| q_edge[i] - q_zero[i] + (q_edge[i] - q_m5[i]) * 2.0 + cur0[i]);
        let check_q: [f64; LEGS] = core::array::from_fn(|i| q_zero[i] - cur0[i] + cal_bad[i]);
        assert!(
            ik.forward(&check_q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
                .is_err(),
            "premise: sent+target must be FK-unsolvable"
        );

        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
        eng.mode = ControlMode::CrankHold { q: q_zero };
        eng.trim.cur = Some(cur0);
        eng.trim.cal = Some(cur0);
        eng.trim.frozen = false;
        // The manually injected trim is a setup teleport, not a command: judge the
        // ticks from here fresh, as `on_at` does.
        eng.last_sent = None;
        eng.accel.reset();
        eng.switch.reset();
        let mut sent_hist: Vec<[f64; LEGS]> = Vec::new();
        // One tick with the trim live and the check passing: sent = q - cur.
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "setup tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        sent_hist.push(q_sim);
        assert!(
            eng.trim.cur.is_some(),
            "premise: the trim must be live before the drop"
        );
        // The drop tick: the check fails, the trim drops, sent is still q - cur.
        eng.trim.cal = Some(cal_bad);
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "drop tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        sent_hist.push(q_sim);
        assert!(
            eng.trim.cal.is_none() && eng.trim.cur.is_none(),
            "premise: the drop cleared cal and cur"
        );
        // The next ticks: only the re-seat keeps the sent command where the drop left it.
        for _ in 0..3 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "post-drop tick tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            sent_hist.push(q_sim);
        }
        let max_acc = sent_hist
            .windows(3)
            .map(|w| {
                (0..LEGS)
                    .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                    .fold(0.0, f64::max)
                    .to_degrees()
            })
            .fold(0.0, f64::max);
        assert!(
            max_acc < 5000.0,
            "the trim drop stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
        );
        let dropped_sent = sent_hist[1];
        for (k, q) in sent_hist.iter().enumerate().skip(2) {
            assert!(
                (0..LEGS).all(|i| q[i].to_bits() == dropped_sent[i].to_bits()),
                "tick {k} after the drop stepped off the dropped sent cranks"
            );
        }
    }

    /// A trim drop in `Trajectory` freezes the trim at the dropped value instead of
    /// dropping it (`reseat_after_trim_drop`): `eng.q` must stay in raw space, or the
    /// intake window until the next tick double-subtracts the trim in
    /// `sent_cranks_now` and a legitimate start is judged displaced by `|cur|`.
    #[test]
    fn a_trajectory_started_in_the_trim_drop_window_is_judged_at_the_sent_cranks() {
        use crate::kin::{DEFAULT_FK_ITERS, DEFAULT_FK_TOL};
        let ik = symmetric_ik();
        let edge = z_edge(&ik);
        let q_edge = ik
            .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let q_m5 = ik
            .solve(&[0.0, 0.0, edge - 5.0, 0.0, 0.0, 0.0], None, None)
            .unwrap();
        let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
        let cur0: [f64; LEGS] = [0.1f64.to_radians(); LEGS];
        // A cal whose `sent + target` check lands past the FK edge: the drop's premise.
        let cal_bad: [f64; LEGS] =
            core::array::from_fn(|i| q_edge[i] - q_zero[i] + (q_edge[i] - q_m5[i]) * 2.0 + cur0[i]);
        let check_q: [f64; LEGS] = core::array::from_fn(|i| q_zero[i] - cur0[i] + cal_bad[i]);
        assert!(
            ik.forward(&check_q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
                .is_err(),
            "premise: sent+target must be FK-unsolvable"
        );

        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 128);
        let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
        // Long enough that the mode is still `Trajectory` on the drop tick.
        let still = vec![ZERO_POSE; 64];
        assert!(
            eng.traj
                .load(1, DT, &still, &crate::engine::spline_curvature(&still))
        );
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "premise: the still start must be accepted"
        );
        eng.trim.cur = Some(cur0);
        eng.trim.cal = Some(cur0);
        eng.last_sent = None;
        eng.accel.reset();
        eng.switch.reset();
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "setup tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        assert!(eng.trim.cur.is_some(), "premise: the trim must be live");
        let mut hist = vec![q_sim];
        // The drop tick: in `Trajectory` the reseat freezes the trim at the dropped value.
        eng.trim.cal = Some(cal_bad);
        let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
        assert!(
            out.tripped.is_none(),
            "drop tick tripped: {:?}",
            out.tripped
        );
        q_sim = out.send_q.unwrap();
        hist.push(q_sim);
        assert!(
            eng.trim.cur.is_some() && eng.trim.cal.is_none(),
            "premise: the Trajectory arm must have frozen the trim at the dropped cur"
        );
        assert!(
            matches!(eng.mode, ControlMode::Trajectory { .. }),
            "premise: the drop must land in the Trajectory freeze arm"
        );
        // The intake window: no tick has overwritten `eng.q` since the drop.

        stage_still_trajectory(&mut eng, 2, ZERO_POSE);
        assert!(
            eng.trajectory_starts_at_command(),
            "a start in the trim-drop window must be judged at the sent cranks, not displaced by cur"
        );
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a start in the trim-drop window at the held pose must be accepted"
        );
        for _ in 0..3 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "post-start tick tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            hist.push(q_sim);
        }
        let max_acc = hist
            .windows(3)
            .map(|w| {
                (0..LEGS)
                    .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                    .fold(0.0, f64::max)
                    .to_degrees()
            })
            .fold(0.0, f64::max);
        assert!(
            max_acc < 5000.0,
            "the window start stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
        );
    }

    /// Starting a trajectory discards the velocity the last tick commanded: a rest-start plan's
    /// first tick reads `v/DT` on the accel guard. Position continuity alone is not enough — a
    /// start from a moving stream or trajectory, first point exactly at the current pose, is
    /// refused while the commanded crank velocity discarded would read over `A_G`.
    #[test]
    fn a_trajectory_start_from_moving_cranks_is_refused_on_velocity_alone() {
        let ik = symmetric_ik();
        let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 256);
        let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
        let poses: Vec<[f64; LEGS]> = (0..=200)
            .map(|k| {
                let u = f64::from(k) / 200.0;
                [0.0, 0.0, 20.0 * (u * u * (3.0 - 2.0 * u)), 0.0, 0.0, 0.0]
            })
            .collect();
        assert!(
            eng.traj
                .load(1, DT, &poses, &crate::engine::spline_curvature(&poses))
        );
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "premise: the start from rest must be accepted"
        );
        for _ in 0..100 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(out.tripped.is_none(), "the move tripped: {:?}", out.tripped);
            q_sim = out.send_q.unwrap();
        }
        let v_max = A_G.to_radians() / eng.rate_hz;
        assert!(
            eng.raw_vel.iter().any(|v| v.abs() > v_max),
            "premise: mid-plan the commanded velocity must exceed one guard tick: {:?}",
            eng.raw_vel
        );
        // A still plan whose first point is exactly the pose being passed through now.
        let here = eng.setpoint;
        stage_still_trajectory(&mut eng, 2, here);
        assert!(
            eng.trajectory_starts_at_command(),
            "premise: the first point is position-continuous"
        );
        assert!(
            !eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a start discarding a guard-tick of velocity must be refused on velocity alone"
        );
        // Braked to rest, the same-shaped start (first point at the held pose) is taken again.
        assert!(eng.apply_cmd(EngineCmd::Hold));
        assert!(
            matches!(eng.mode, ControlMode::CrankBrake { .. }),
            "premise: the Hold mid-plan must brake, mode {:?}",
            eng.mode.kind()
        );
        for _ in 0..400 {
            if matches!(eng.mode, ControlMode::CrankHold { .. }) {
                break;
            }
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "the brake tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
        }
        assert!(
            matches!(eng.mode, ControlMode::CrankHold { .. }),
            "premise: the brake must end in CrankHold"
        );
        let held = eng.setpoint;
        stage_still_trajectory(&mut eng, 3, held);
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a start from the braked-to-rest cranks must be accepted"
        );
        for _ in 0..3 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "post-start tick tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
        }
    }

    /// A trajectory may start while the trim is still ramping: `cur` is subtracted on both
    /// sides of the start check, so it cancels, and the ramp's own accel is already reserved
    /// inside `A_G`. `cur ≠ target` with a live ramp velocity is the mid-ramp state no live-trim
    /// start test had covered.
    #[test]
    fn a_trajectory_may_start_while_the_trim_is_mid_ramp() {
        let ik = symmetric_ik();
        let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
        let cur_mid: [f64; LEGS] = [0.1f64.to_radians(); LEGS];
        let target: [f64; LEGS] = [0.2f64.to_radians(); LEGS];
        let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 16);
        let (mut t, mut seq, mut q_sim) = bring_on(&mut eng, q_zero);
        eng.trim.cur = Some(cur_mid);
        eng.trim.target = Some(target);
        eng.trim.cal = Some(target);
        eng.trim.vel = Some([0.03; LEGS]);
        eng.last_sent = None;
        eng.accel.reset();
        eng.switch.reset();
        stage_still_trajectory(&mut eng, 1, ZERO_POSE);
        assert!(
            eng.trajectory_starts_at_command(),
            "premise: mid-ramp, cur cancels on both sides of the check"
        );
        assert!(
            eng.apply_cmd(EngineCmd::StartTrajectory { start_t: t }),
            "a start with the trim mid-ramp must be accepted"
        );
        let mut hist = Vec::new();
        for k in 0..60 {
            let out = tick(&mut eng, &mut t, &mut seq, BoardState::On, q_sim);
            assert!(
                out.tripped.is_none(),
                "mid-ramp start tick {k} tripped: {:?}",
                out.tripped
            );
            q_sim = out.send_q.unwrap();
            hist.push(q_sim);
            if k == 9 {
                let cur = eng.trim.cur.expect("the trim stays live");
                assert!(
                    cur[0] > cur_mid[0],
                    "premise: ten ticks in, the ramp must have moved cur toward the target: {cur:?}"
                );
            }
        }
        let max_acc = hist
            .windows(3)
            .map(|w| {
                (0..LEGS)
                    .map(|i| (((w[2][i] - w[1][i]) - (w[1][i] - w[0][i])) / (DT * DT)).abs())
                    .fold(0.0, f64::max)
                    .to_degrees()
            })
            .fold(0.0, f64::max);
        assert!(
            max_acc < 5000.0,
            "the mid-ramp start stepped the sent command: {max_acc:.0} deg/s^2 over the guard"
        );
    }

    /// An encoder jump must not create a long brake: `enter_crank_brake` clamps each
    /// leg's initial brake velocity to the crank ceiling `V_MAX_RAD_S`.
    #[test]
    fn brake_velocity_from_a_jumped_reading_is_clamped() {
        let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 200e-6, 1.0, 16);
        let q_at_rest = eng.q;
        let (t, _seq, _) = bring_on(&mut eng, q_at_rest);
        eng.mode = ControlMode::Trajectory {
            start_t: t,
            dt: 0.005,
            len: 1,
            id: 7,
        };
        eng.raw_vel = [100.0; LEGS];
        eng.last_raw_q = eng.q;
        eng.last_raw_t = t;
        assert!(eng.apply_cmd(EngineCmd::Hold));
        let ControlMode::CrankBrake { v0, dur, .. } = eng.mode else {
            panic!(
                "premise: the jumped velocity must enter a crank brake, got {:?}",
                eng.mode.kind()
            );
        };
        assert!(
            v0.iter().all(|v| v.abs() <= V_MAX_RAD_S + 1e-12),
            "brake velocity past the crank ceiling: {v0:?}"
        );
        let dur_max = V_MAX_RAD_S.to_degrees() / (A_G / 2.0);
        assert!(
            dur <= dur_max + 1e-9,
            "brake duration {dur} s past the clamped bound {dur_max} s"
        );
    }
}
