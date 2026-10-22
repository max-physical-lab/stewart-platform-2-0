"""The env's observation: what the host has (the actor's), then the privileged rest (the critic's).

Actor (ACTOR = 70, physical units scaled to O(1)):
  filter     est pos/100 mm, est vel/500 mm/s, est bias/500 mm/s², σ/10 mm, ok                       8
  camera     the last H = 8 frames, newest last: x/100, y/100 (mm, plate frame, as read), age/0.1 s
             (now − exposure stamp), 1 (0: no frame yet)                                              32
  actions    the last A = 3 executed actions (after the shield), newest last                          18
  encoders   the latest reads' pose off the base / the action box, each drive's read age / 20 ms
             (rl/encoder.py; zeros when the run's `enc` is off: the ablation)                          12
Critic (CRITIC = 33): true pos/100, true vel/500 (finite difference over the step), the plate's pose off the base
/ the action box, level/1.5°, latency/40 ms, noise/1 px, the drive's DR scales − 1 (kp, kv, ceiling, inertia), the
true disturbance (ball-equivalent mm/s² / 1000) now and 0.1, 0.2, 0.4 s ahead (the OU part held at its present
value), the impulses due within 0.2 s (Δv mm/s / 600).
"""

from __future__ import annotations

import numpy as np

from .disturb import accel, kicks

H, A = 8, 3
ACTOR = 8 + 4 * H + 6 * A + 12
ENC_AGE = 0.02  # s
CRITIC = 33
AHEAD = (0.0, 0.1, 0.2, 0.4)  # s


def actor(o: np.ndarray, kf, idx, hist: np.ndarray, t_now: np.ndarray, acts: np.ndarray, enc=None, bias: bool = True,
          aux=None) -> None:
    """o[:, :ACTOR] for envs idx; hist (k, H, 4) [stamp, arrival, x, y] (arrival 0: empty); acts (k, A, 6); enc
    (pose / box (k, 6), age s (k, 6)) or None (zeros); aux (k, 12) in the same slot instead (the residual family's:
    rl/residual.py, its LQR's u and tilt rate; the encoders are then not seen)."""
    ok = kf.ok[idx]
    x = kf.x[idx]
    o[:, 0:2] = np.where(ok[:, None], x[:, :, 0] / 100, 0)
    o[:, 2:4] = np.where(ok[:, None], x[:, :, 1] / 500, 0)
    o[:, 4:6] = np.where(ok[:, None], x[:, :, 2] / 500, 0) if bias else 0  # bias False: the ablation (zeros)
    o[:, 6] = np.where(ok, np.sqrt(np.maximum(kf.P[idx, 0, 0], 0)) / 10, 0)
    o[:, 7] = ok
    have = hist[:, :, 1] > 0
    cam = np.stack([hist[:, :, 2] / 100, hist[:, :, 3] / 100, (t_now[:, None] - hist[:, :, 0]) / 0.1, have], -1)
    o[:, 8:8 + 4 * H] = np.where(have[..., None], cam, 0).reshape(len(idx), -1)
    c = 8 + 4 * H + 6 * A
    o[:, 8 + 4 * H:c] = acts.reshape(len(idx), -1)
    if enc is not None:
        o[:, c:c + 6], o[:, c + 6:c + 12] = enc[0], enc[1] / ENC_AGE
    if aux is not None:
        if enc is not None:
            raise ValueError("the encoders' slot holds the residual's aux view: not both")
        o[:, c:c + 12] = aux


def critic(o: np.ndarray, pos, vel, pose_u, ep, idx, drive_s, lv, t_now, ou) -> None:
    """o[:, ACTOR:] for envs idx; pose_u the plate's offset in boxes in the region's coordinates (rl/region.py unit:
    a pivot frame's pure tilt reads 0 on x, y); lv the envs' levels (rows idx), ou their OU states."""
    c = ACTOR
    o[:, c:c + 2] = pos / 100
    o[:, c + 2:c + 4] = vel / 500
    o[:, c + 4:c + 10] = pose_u  # (an axis held at home: 0)
    o[:, c + 10:c + 12] = ep.level[idx] / 1.5
    o[:, c + 12] = ep.latency[idx] / 0.04
    o[:, c + 13] = ep.noise_px[idx]
    o[:, c + 14:c + 18] = drive_s - 1
    for j, dt in enumerate(AHEAD):
        o[:, c + 18 + 3 * j:c + 21 + 3 * j] = accel(lv, t_now + dt, ou) / 1000
    o[:, c + 30:c + 33] = kicks(lv, t_now, t_now + 0.2) / 600
