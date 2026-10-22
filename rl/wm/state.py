"""What the world model sees of rl/env.py PoseEnv: its compact true state, the exogenous forcing, the episode's context.

state (S_DIM): the plate's joints (x y z m, yaw pitch roll rad) and their rates, the ball's position (m, world) and its
linear and angular velocity, the cranks' angles and rates (the drive model's state, rl/drivekern.py), the last
setpoint and the encoders' read pose (off the base, boxes: the delta action is taken off the read), and the ball's
plate-frame xy (mm / 100) and gap (mm / 10): derived, but they are what the reward and the metric read.
forcing (3): the force on the ball over the step (N, its substeps' mean: rl/forcing.py; exogenous, SuperMimic's
pushes made an input, as the oracle knows F). context (C_DIM): the episode's DR draw (rl/dr.py Episode, the ball's)."""

from __future__ import annotations

import numpy as np

from ..region import unit

S_DIM, C_DIM = 6 + 6 + 3 + 6 + 6 + 6 + 6 + 6 + 3, 13
BALL_XY = slice(S_DIM - 3, S_DIM - 1)  # the ball's plate-frame xy in the state (mm / 100)


def state(env) -> np.ndarray:
    """(B, S_DIM) float32: every env's state now."""
    m = env.models[0]
    S, nq = env.S, m.nq
    B = env.num_envs
    idx = np.arange(B)
    pos, gap = env._truth(idx)
    read = unit(env.enc.pose(idx, env.ep.level))
    sp = unit(env.sp - env.base) if env.action != "delta" else env.held
    return np.concatenate([S[:, 1:7], S[:, 1 + nq:7 + nq], S[:, 7:10], S[:, 7 + nq:13 + nq], env.q, env.qd, sp, read,
                           pos / 100, gap[:, None] / 10], 1).astype(np.float32)


def forcing(env) -> np.ndarray:
    """(B, 3) float32: the step's mean force on the ball (N), read after env.step."""
    return env.U[:, :, env.xcol:env.xcol + 3].mean(1).astype(np.float32)


def context(env) -> np.ndarray:
    """(B, C_DIM) float32: the episode's draw: drive × (kp, kv, ceiling, inertia), ball mass (g) and k, latency (ms),
    noise (px), level (deg, 2), the cranks' mean extra delay (ms), the camera's bias (mm, 2)."""
    ep = env.ep
    return np.concatenate([ep.drive, env.mass[:, None] * 1e3, env.kball[:, None], ep.latency[:, None] * 1e3,
                           ep.noise_px[:, None], ep.level, ep.ddelay.mean(1, keepdims=True) * 1e3, ep.cam_bias],
                          1).astype(np.float32)
