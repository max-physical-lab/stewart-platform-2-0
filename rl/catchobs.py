"""The Catch env's observation: a short history of what the host has (the actor's), then the privileged rest (critic).

Actor (ACTOR = 76, physical units scaled to O(1)); nothing filtered, predicted or planned:
  camera     the last H = 8 frames (rl/catchhost.py), newest last: the ball's decoded world point x/200, y/200,
             (z − plate top)/1000 (mm; through the host's belief of the plate, noisy), age/0.1 s (now − exposure stamp), 1
             (0: no frame yet)                                                                            40
  actions    the last A = 3 actions as the actor asked them (a ∈ [−1, 1]⁶, before the shield), newest last  18
  setpoint   the setpoint held now, (u − WAIT)/SPAN (the pose action's last; the rate action's integral)             6
  encoders   the latest reads' pose off the base / SPAN, each drive's read age / 20 ms (rl/encoder.py)   12
The history is what lets the policy adapt: its e, μ, the hidden level, the camera's latency show only in how the frames
move against its own actions (RMA/JuggleRL-style, no explicit system-ID head; arXiv 2509.24892, 2107.04034).
Critic (CRITIC = 29): the ball's true plate-frame position/100, world velocity/1000, spin/50, the plate's pose off
the base / SPAN, level/1.5°, latency/40 ms, noise/1 px, e, μ, e_x (impact), Cd scale, ball type, the drive's DR scales − 1
(kp, kv, ceiling, inertia), the time fraction.
"""

from __future__ import annotations

import numpy as np

H, A = 8, 3
ACTOR = 5 * H + 6 * A + 6 + 12
CRITIC = 29
ENC_AGE = 0.02  # s


def actor(o: np.ndarray, hist: np.ndarray, t_now: np.ndarray, acts: np.ndarray, held: np.ndarray, enc_pose: np.ndarray, enc_age: np.ndarray,
          z0: float) -> None:
    """o[:, :ACTOR]: hist (k, H, 8) [stamp, arrival, u, v, d, x, y, z] (arrival 0: empty); acts (k, A, 6); held (k, 6) the setpoint in SPANs off WAIT; enc_pose (k, 6)
    already in boxes; enc_age (k, 6) s; z0 the plate top's world z (mm)."""
    k = len(o)
    have = hist[:, :, 1] > 0
    cam = np.stack([hist[:, :, 5] / 200, hist[:, :, 6] / 200, (hist[:, :, 7] - z0) / 1000, (t_now[:, None] - hist[:, :, 0]) / 0.1, have], -1)
    o[:, :5 * H] = np.where(have[..., None], cam, 0).reshape(k, -1)
    o[:, 5 * H:5 * H + 6 * A] = acts.reshape(k, -1)
    c = 5 * H + 6 * A
    o[:, c:c + 6] = held
    c += 6
    o[:, c:c + 6], o[:, c + 6:c + 12] = enc_pose, enc_age / ENC_AGE


def critic(o: np.ndarray, pos, vel, spin, pose_u, level, latency, noise, e, mu, ex, cd, ball, drive, frac) -> None:
    c = ACTOR
    o[:, c:c + 3] = pos / 100
    o[:, c + 3:c + 6] = vel / 1000
    o[:, c + 6:c + 9] = spin / 50
    o[:, c + 9:c + 15] = pose_u
    o[:, c + 15:c + 17] = level / 1.5
    o[:, c + 17] = latency / 0.04
    o[:, c + 18] = noise
    o[:, c + 19], o[:, c + 20], o[:, c + 21], o[:, c + 22], o[:, c + 23] = e, mu, ex, cd, ball
    o[:, c + 24:c + 28] = drive - 1
    o[:, c + 28] = frac


def observe(env, idx: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """The observation (actor, then critic) of a CatchEnv's envs idx, the ball's plate-frame position `pos` (mm)."""
    from .catchenv import SPAN
    from .model import POSE_OF_JOINT, SI

    o = np.zeros((len(idx), ACTOR + CRITIC), np.float32)
    t_now = env.tick0[idx] * env.tick
    enc = env.enc.pose(idx, env.ep.level[idx]) / SPAN
    actor(o, env.hist[idx], t_now, env.acts[idx], (env.u[idx] - env.wait) / SPAN, enc, env.enc.age(idx, t_now), env.z0)
    S = env.st[idx, -1] if env.steps[idx].any() else env._state(idx)
    plate = np.empty((len(idx), 6))
    plate[:, POSE_OF_JOINT] = S[:, 1:7] / SI[POSE_OF_JOINT]
    cr = env.crit[idx]
    critic(o, pos, S[:, 20:23] * 1e3, S[:, 23:26], (plate - env.base) / SPAN, env.ep.level[idx], env.ep.latency[idx], env.ep.noise_px[idx],
           cr[:, 0], cr[:, 1], cr[:, 2], cr[:, 3], env.ball[idx], env.ep.drive[idx], env.steps[idx] / env.steps_max)
    return o
