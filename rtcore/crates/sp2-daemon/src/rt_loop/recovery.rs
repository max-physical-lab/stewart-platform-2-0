//! The recovery lease and command decisions of the tick loop (`super`): whether a
//! camera-recovery trajectory may start or be renewed, and for how long its evidence
//! stays live. The reply codes that name a command's outcome live here too, judged
//! from the engine the command was refused by.

use sp2_core::engine::{Abandon, ControlEngine, ControlMode, EngineCmd};

use super::{LinkFlags, StepTimes};

#[derive(Debug, Clone, Copy)]
pub(super) struct RecoveryPlan {
    pub(super) id: u64,
    pub(super) expires_at: Option<f64>,
    pub(super) completed: bool,
}

impl LinkFlags {
    pub(super) fn cancel_recovery(&mut self) {
        if let Some(plan) = &mut self.recovery {
            plan.expires_at = Some(0.0); // spent; only a new upload can arm it again
            plan.completed = false;
        }
    }
}

pub(super) fn expire_recovery(engine: &mut ControlEngine, flags: &LinkFlags, mono: f64) -> bool {
    let Some(plan) = flags.recovery else {
        return false;
    };
    if let Some(deadline) = plan.expires_at
        && (!mono.is_finite() || mono >= deadline)
        && running_trajectory(engine, plan.id)
    {
        engine.invalidate_motion(Abandon::RecoveryEvidenceExpired);
        return true;
    }
    false
}

pub(super) const MAX_RECOVERY_LEASE_S: f64 = 0.30;

pub(super) fn valid_recovery_lease(mono: f64, expires_at: f64) -> bool {
    let remaining = expires_at - mono;
    remaining > 0.0 && remaining <= MAX_RECOVERY_LEASE_S
}

pub(super) fn running_trajectory(engine: &ControlEngine, id: u64) -> bool {
    matches!(engine.mode, ControlMode::Trajectory { id: active, .. } if active == id)
}

/// Why the start of the trajectory `id` was refused, in the order `apply_cmd` judges it (`tick.rs`): the
/// reply names the refusal (rule 13) instead of one generic rejection for every cause.
fn trajectory_refusal_code(engine: &ControlEngine, id: u64) -> &'static str {
    if engine.traj.is_empty() {
        "empty trajectory"
    } else if engine.traj.id() != id {
        "another trajectory is staged"
    } else if engine.lost_pose() {
        "lost pose"
    } else if matches!(engine.mode, ControlMode::CrankBrake { .. }) {
        "braking"
    } else if !engine.commanded_at_rest() {
        "not at rest"
    } else if !engine.trajectory_starts_at_command() {
        "discontinuous start"
    } else {
        "command rejected by control engine"
    }
}

/// Why a pose stream was refused, in the order `apply_cmd` judges it (`tick.rs`).
fn pose_refusal_code(engine: &ControlEngine) -> &'static str {
    if engine.lost_pose() {
        "lost pose"
    } else if matches!(engine.mode, ControlMode::CrankBrake { .. }) {
        "braking"
    } else if matches!(engine.mode, ControlMode::Trajectory { .. }) {
        "trajectory running"
    } else if engine.held_without_pose() {
        "held without a pose"
    } else {
        "command rejected by control engine"
    }
}

pub(super) fn cmd_reply_code(engine: &ControlEngine, cmd: EngineCmd, ok: bool) -> &'static str {
    if !ok {
        return match cmd {
            EngineCmd::StartTrajectory { id, .. } => trajectory_refusal_code(engine, id),
            EngineCmd::SetPoseTarget { .. } => pose_refusal_code(engine),
            _ => "command rejected by control engine",
        };
    }
    match cmd {
        EngineCmd::Stop => "stop",
        EngineCmd::Hold => "hold",
        EngineCmd::StartTrajectory { .. } => "started",
        EngineCmd::SetPoseTarget { .. } => "pose",
        #[cfg(machine = "stewart")]
        EngineCmd::StreamRegion(_) => "stream region",
        EngineCmd::SetCalZero(_) => "cal set",
        EngineCmd::FreezeTrim => "trim frozen",
    }
}

pub(super) fn recovery_reply_code(engine: &ControlEngine, traj_id: u64, ok: bool) -> &'static str {
    if ok {
        "start recovery"
    } else {
        trajectory_refusal_code(engine, traj_id)
    }
}

pub(super) fn recovery_command(
    engine: &mut ControlEngine,
    flags: &mut LinkFlags,
    time: StepTimes,
    traj_id: u64,
    expires_at: f64,
    start: bool,
) -> bool {
    let Some(plan) = flags.recovery.as_mut().filter(|plan| plan.id == traj_id) else {
        return false;
    };
    if plan.completed {
        return !start; // the host still monitors until the platform settles at Home
    }
    if !valid_recovery_lease(time.mono, expires_at) {
        return false;
    }
    if start {
        if plan.expires_at.is_some()
            || !matches!(
                engine.mode,
                ControlMode::Hold { .. } | ControlMode::CrankHold { .. }
            )
            || !engine.apply_cmd(EngineCmd::StartTrajectory {
                id: traj_id,
                start_t: time.tag,
            })
        {
            return false;
        }
        engine.trim.frozen = true;
    } else if !running_trajectory(engine, traj_id)
        || !plan.expires_at.is_some_and(|prior| expires_at > prior)
    {
        return false;
    }
    plan.expires_at = Some(expires_at);
    true
}

#[cfg(all(test, machine = "stewart"))]
mod tests;
