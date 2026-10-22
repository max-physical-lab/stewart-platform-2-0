"""The host's ball estimate as the hybrid's gradient sees it (rl/kernels.py expose, rl/kf.py, rl/residual.py res_ticks):
values stay the real filter's; this is only the path by which the residual reaches the estimate the LQR acts on.

- the frame: the ball read in the plate frame of the host's belief, the setpoint `belief_lag` earlier (not the plate's
  true pose): small angles, x_b = x + (p − p_b) + z_c·(ψ − ψ_b), y_b = y + (p_y − p_by) − z_c·(φ − φ_b), x the true
  plate-frame position, z_c the ball centre's height over the pose origin;
- the latency L (each env's camera latency + half a frame period): the estimate at t is the frame of t − L carried
  to t with its rate (over a frame period) and the filter's prediction, the double integral of the acceleration it
  expects from the commanded tilt (expd, the setpoint lagged kf_lag: balance/estimator.py ball_accel)."""

from __future__ import annotations

import math

import numpy as np
import torch as th

from balance.ctlkernel import G_MM

DEG = math.pi / 180


class Estimate:
    def __init__(self, env, nh: int):
        self.tick, self.zc = env.tick, env.top + env.rb
        self.nb = int(round(env.law["belief_lag"] / env.tick))  # ticks the belief lags the setpoint
        self.nf = max(1, int(round(1.0 / (env.fps * env.tick))))  # ticks per frame
        self.nl = np.clip(np.round((env.ep.latency + 0.5 / env.fps) / env.tick).astype(np.int64), 1, nh - self.nf - 1)
        self.g = 1 - math.exp(-env.tick / env.law["kf_lag"]) if env.law["kf_lag"] > 0 else 1.0
        i = np.arange(nh)
        self.w_p = th.as_tensor(np.where(i[None] < self.nl[:, None], (i[None] + 1) * env.tick ** 2, 0.0))[..., None]
        self.w_v = th.as_tensor(np.where(i[None] < self.nl[:, None], env.tick, 0.0))[..., None]
        self.k = float(env.ball.k)

    def read(self, zh: th.Tensor, ah: th.Tensor) -> tuple[th.Tensor, th.Tensor]:
        """The estimate's (pos, vel) path now from the per-tick histories (index 0: the last tick): zh the belief-frame
        reads, ah the filter's expected acceleration."""
        rows = th.arange(zh.shape[0])
        nl = th.as_tensor(self.nl)
        z0, z1 = zh[rows, nl], zh[rows, nl + self.nf]
        vel = (z0 - z1) / (self.nf * self.tick)
        lat = (nl * self.tick)[:, None]
        return z0 + vel * lat + (self.w_p * ah).sum(1), vel + (self.w_v * ah).sum(1)

    def accel(self, expd: th.Tensor) -> th.Tensor:
        """balance/estimator.py ball_accel at the expected tilt (roll, pitch deg), yaw 0: (B, 2) mm/s²."""
        r, p = expd[:, 0:1] * DEG, expd[:, 1:2] * DEG
        return th.cat([G_MM * th.sin(p), -G_MM * th.cos(p) * th.sin(r)], 1) / (1 + self.k)

    def frame(self, xy: th.Tensor, pose: th.Tensor, belief: th.Tensor) -> th.Tensor:
        """The read x_b (B, 2) of the true ball xy (mm) on the plate at pose (mm, deg) through the belief pose."""
        d = pose - belief
        return xy + d[:, 0:2] + self.zc * th.stack([d[:, 4], -d[:, 3]], 1) * DEG
