//! Lock-free, zero-allocation 800 Hz control tick engine (`sp2-core::engine`).
//!
//! Replaces the scattered state across `host/session/host.py`, `host/served/realrun.py`,
//! and `host/machine/realmachine.py` with one deterministic `step()` function.

use crate::LEGS;
use crate::clock::ClockModel;
use crate::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LashIK, ZERO_POSE};
use crate::safety::{AccelGuard, GuardTrip, SourceLabel, SourceSwitch, check_jump};
use crate::wire::{BoardState, QOK_ALL};

use super::modes::{ControlMode, EngineCmd, ModeKind, TrajectoryStore};
use super::state::{EncoderReading, MachineState, SetpointHistory, StatusSnapshot};
use super::trim::TrimState;

const FAR_S: f64 = 0.25;

const FK_SEEDS: [[f64; LEGS]; 4] = [
    [0.0, 0.0, 20.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, -20.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 0.0, 10.0, 0.0, 0.0],
    [0.0, 0.0, 0.0, 0.0, 10.0, 0.0],
];

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TickInput {
    pub t: f64,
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
    pub stream_expired: bool,
    pub tripped: Option<GuardTrip>,
    pub resynced: u64,
    pub trips: u64,
}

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
    pub trim: TrimState,
    fk_guess: [f64; LEGS],
    far_t: f64,
    prev_board: Option<BoardState>,
    lost_pose: bool,
    unreachable: bool,
    halting: bool,
    tripped: Option<GuardTrip>,
    trips: u64,
    resynced: u64,
    last_sent: Option<([f64; LEGS], f64)>,
    accel: AccelGuard,
    switch: SourceSwitch,
    stream_expired: bool,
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
            trim: TrimState::new(rate_hz),
            fk_guess: ZERO_POSE,
            far_t: f64::NEG_INFINITY,
            prev_board: None,
            lost_pose: false,
            unreachable: false,
            halting: false,
            tripped: None,
            trips: 0,
            resynced: 0,
            last_sent: None,
            accel: AccelGuard::new(),
            switch: SourceSwitch::new(rate_hz),
            stream_expired: false,
        }
    }

    pub fn apply_cmd(&mut self, cmd: EngineCmd) -> bool {
        match cmd {
            EngineCmd::Stop => {
                self.trim.frozen = true;
                self.mode = ControlMode::Hold {
                    pose: self.setpoint,
                };
                self.stream_expired = false;
                true
            }
            EngineCmd::Hold => {
                self.mode = ControlMode::Hold {
                    pose: self.setpoint,
                };
                self.stream_expired = false;
                true
            }
            EngineCmd::StartTrajectory { start_t } => {
                if !self.state.allows_motion_command() || self.traj.is_empty() || self.lost_pose {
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
                if !self.state.allows_motion_command()
                    || self.lost_pose
                    || !pose.iter().all(|v| v.is_finite())
                {
                    return false;
                }
                self.trim.frozen = false;
                self.stream_expired = false;
                self.mode = ControlMode::PoseStream {
                    target: pose,
                    expires_at,
                };
                true
            }
            EngineCmd::SetCrankTarget { q, expires_at } => {
                if !self.state.allows_motion_command() || !q.iter().all(|v| v.is_finite()) {
                    return false;
                }
                self.trim.frozen = false;
                self.stream_expired = false;
                self.mode = ControlMode::CrankStream {
                    q_target: q,
                    expires_at,
                };
                true
            }
            EngineCmd::SetCalZero(cal) => {
                self.trim.cal = cal;
                true
            }
            EngineCmd::ClearTrip => {
                if !self.state.is_driving() {
                    self.tripped = None;
                    self.halting = false;
                    true
                } else {
                    false
                }
            }
        }
    }

    pub fn is_trim_frozen(&self) -> bool {
        self.trim.frozen
    }

    pub fn step(&mut self, input: TickInput) -> TickOutput {
        let t = input.t;
        let board = input.status.map(|s| s.board_state);
        let qok = input.status.map_or(0, |s| s.qok);

        if input.emergency_stop {
            self.trim.frozen = true;
            self.mode = ControlMode::Hold {
                pose: self.setpoint,
            };
            self.halting = true;
            self.last_sent = None;
            self.accel.reset();
            self.state = MachineState::Stopped;
            return self.output(None, true, input.status);
        }

        if let Some(st) = input.status {
            let off = st.off_s.is_finite().then_some(st.off_s);
            self.clock.sample(t, st.now_s, off);
        }

        let is_on = input.link_up && board == Some(BoardState::On) && qok == QOK_ALL;
        let was_on = self.prev_board == Some(BoardState::On);
        self.prev_board = board;

        if self.halting {
            if board == Some(BoardState::On) {
                self.state = MachineState::Stopped;
                return self.output(None, false, input.status);
            }
            self.halting = false;
        }

        self.trim
            .update(t, is_on, self.lost_pose, &self.setpoint, self.lash.as_ref());

        if let Some(st) = input.status {
            let mut q_host = st.q_rad;
            if let Some(trim) = self.trim.cur {
                for i in 0..LEGS {
                    q_host[i] += trim[i];
                }
            }
            self.enc.update(&st.t_s, &q_host);
        }

        let (raw_q, is_mode_path) = if !is_on || !was_on || self.lost_pose {
            (self.follow_truth(t, is_on, was_on), false)
        } else {
            (self.step_mode(t), true)
        };

        self.history.push(t, self.setpoint);
        let (q_kept, dropped) =
            self.trim
                .apply(&self.ik, raw_q, &self.setpoint, is_on, self.lost_pose);
        if dropped {
            self.q = q_kept;
            if let Some(p) = self.solve_fk(t, &q_kept) {
                self.setpoint = p;
                if matches!(self.mode, ControlMode::Hold { .. }) {
                    self.mode = ControlMode::Hold { pose: p };
                }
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

        if is_on {
            if self.last_sent.is_none() {
                self.tripped = None;
            }
            let reads = input.status.map_or([f64::NAN; LEGS], |s| s.q_rad);
            let last_ref = self.last_sent.as_ref().map(|(q, ts)| (q, *ts));
            match check_jump(&q_cont, last_ref, &reads, t, self.rate_hz)
                .and_then(|()| self.accel.push(t, &q_cont))
            {
                Ok(()) => {
                    self.last_sent = Some((q_cont, t));
                    send_q = Some(q_cont);
                }
                Err(trip) => {
                    self.tripped = Some(trip);
                    self.trips += 1;
                    self.halting = true;
                    self.last_sent = None;
                    self.accel.reset();
                    self.mode = ControlMode::Hold {
                        pose: self.setpoint,
                    };
                    power_stop = true;
                }
            }
        } else if board != Some(BoardState::On) {
            self.last_sent = None;
            self.accel.reset();
        }

        self.state = MachineState::from_board(input.link_up, board, qok, self.halting);
        self.output(send_q, power_stop, input.status)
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
            q_cmd: send_q.unwrap_or(self.q),
            q_read: status.map_or([f64::NAN; LEGS], |s| s.q_rad),
            unreachable: self.unreachable,
            lost_pose: self.lost_pose,
            stream_expired: self.stream_expired,
            tripped: self.tripped,
            resynced: self.resynced,
            trips: self.trips,
        }
    }

    fn follow_truth(&mut self, t: f64, is_on: bool, was_on: bool) -> [f64; LEGS] {
        let now_q = self.enc.at(self.clock.local(t));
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

    fn step_mode(&mut self, t: f64) -> [f64; LEGS] {
        match self.mode {
            ControlMode::Hold { pose } => self.command_pose(pose),
            ControlMode::Trajectory { start_t, .. } => {
                let (pose, done) = self.traj.eval(t - start_t);
                if done {
                    self.mode = ControlMode::Hold { pose };
                }
                self.command_pose(pose)
            }
            ControlMode::PoseStream { target, expires_at } => {
                if t > expires_at {
                    self.stream_expired = true;
                    self.mode = ControlMode::Hold {
                        pose: self.setpoint,
                    };
                    self.command_pose(self.setpoint)
                } else {
                    self.command_pose(target)
                }
            }
            ControlMode::CrankStream {
                q_target,
                expires_at,
            } => {
                if t > expires_at {
                    self.stream_expired = true;
                    self.mode = ControlMode::Hold {
                        pose: self.setpoint,
                    };
                    self.command_pose(self.setpoint)
                } else {
                    self.q = q_target;
                    self.unreachable = false;
                    q_target
                }
            }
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
        if !q.iter().all(|v| v.is_finite()) {
            return None;
        }
        if let Ok(p) = self
            .ik
            .forward(q, &self.fk_guess, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
        {
            self.fk_guess = p;
            return Some(p);
        }
        if let Ok(p) = self
            .ik
            .forward(q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
        {
            self.fk_guess = p;
            return Some(p);
        }
        if t - self.far_t >= FAR_S {
            self.far_t = t;
            for seed in &FK_SEEDS {
                if let Ok(p) = self.ik.forward(q, seed, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) {
                    self.fk_guess = p;
                    return Some(p);
                }
            }
        }
        None
    }
}
