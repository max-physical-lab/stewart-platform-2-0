//! The recovery lease and command decisions of the tick loop (`super`): whether a
//! camera-recovery trajectory may start or be renewed, and for how long its evidence
//! stays live. The reply codes that name a command's outcome live here too, judged
//! from the engine the command was refused by.

use sp2_core::engine::{ControlEngine, ControlMode, EngineCmd};

use super::{LinkFlags, StepTimes};

pub(super) const MAX_RECOVERY_LEASE_S: f64 = 0.30;

pub(super) fn valid_recovery_lease(mono: f64, expires_at: f64) -> bool {
    let remaining = expires_at - mono;
    remaining > 0.0 && remaining <= MAX_RECOVERY_LEASE_S
}

pub(super) fn running_trajectory(engine: &ControlEngine, id: u64) -> bool {
    matches!(engine.mode, ControlMode::Trajectory { id: active, .. } if active == id)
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
            || engine.traj.id() != traj_id
            || !matches!(engine.mode, ControlMode::Hold { .. })
            || !engine.apply_cmd(EngineCmd::StartTrajectory { start_t: time.tag })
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
