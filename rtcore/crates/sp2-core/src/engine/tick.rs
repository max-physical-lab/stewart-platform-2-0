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

mod brake;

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
    stream_expiries: u64,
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
            stream_expiries: 0,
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
                // cranks have no pose: the first command would step by the difference. A
                // takeover mid-trajectory reseeds the filter at rest below, discarding the
                // velocity the trajectory is commanding in one tick (#1685): refused while
                // it owns the command; streams are resent, so the takeover lands at rest.
                if !self.state.allows_motion_command()
                    || self.lost_pose
                    || !expires_at.is_finite()
                    || !pose.iter().all(|v| v.is_finite())
                    || matches!(self.mode, ControlMode::CrankBrake { .. })
                    || matches!(self.mode, ControlMode::Trajectory { .. })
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
                    // the daemon observes a tick's link time before it applies that tick's commands (`observe_clock`)
                    rx_s: self.last_t,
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
            EngineCmd::FreezeTrim => self.freeze_trim(),
        }
    }

    /// One deterministic control tick: judge the stall, the turn relabels, the emergency
    /// stop and the finite clocks first (each may end the tick with nothing driven), then
    /// fold the status into the trim and encoders, step the active mode (or follow the
    /// measured cranks while off or lost), and pass the command through the accel guard
    /// before it is sent. Zero allocation; the output's `power_stop` carries any stop
    /// this tick decided.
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
            stream_expiries: self.stream_expiries,
            aim_age_s: self.aim_age_s(),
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

    /// `TickOutput::aim_age_s`.
    fn aim_age_s(&self) -> f64 {
        let followed = self.stream_expired || matches!(self.mode, ControlMode::PoseStream { .. });
        if self.state == MachineState::On && followed {
            self.tube.aim_age_s(self.last_t)
        } else {
            f64::NAN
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
                    self.stream_expired = false;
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
            ControlMode::PoseStream {
                target,
                expires_at,
                rx_s,
            } => {
                if !expires_at.is_finite() || link_t > expires_at {
                    if !self.stream_expired {
                        self.stream_expired = true;
                        self.stream_expiries += 1;
                    }
                    self.brake_pose_stream()
                } else {
                    // the filter is aimed along the chain of certified targets, not at the latest of them (`Tube::aim`)
                    let aim = self
                        .tube
                        .aim(&self.pose_filter, self.filter_dt(), &target, rx_s);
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
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod tests;
