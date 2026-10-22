"""The host's belief of the plate's pose that a camera frame is read through (rl/kernels.py expose; host/host.py
belief; the camera is fixed to the frame, so its ray meets the plate where the host believes the plate is):

  lagged     the setpoint in force LAG (law belief_lag) earlier: host/host.py's own (the ring itself)
  encoder    each drive's latest 0x31 sample stamped by the tick (rl/encoder.py: its slot in the rotation, the serve
             delay and the quantization; the stamp is exact, A7), through the linear FK, in the encoders' frame (the
             setpoint's: the zero error stays invisible): no extrapolation
  encoder_x  each drive's sample carried to the tick by the setpoint's own crank motion since it was taken,
             Jq·(sp(τ − LAG) − sp(t_k − LAG)) (the plate follows its setpoint LAG late)

A sample counts at a tick once stamped (the frame reaches the host 10–40 ms after its exposure, so every sample
stamped before the exposure has arrived by then: LINK is 2 ms). Per host tick (rl/kernels.py reads one per frame)."""

from __future__ import annotations

import numpy as np

from .drivekern import RING
from .model import SI

BELIEFS = ("lagged", "encoder", "encoder_x")


class Belief:
    def __init__(self, env, kind: str):
        if kind not in BELIEFS:
            raise ValueError(f"belief {kind!r}: one of {BELIEFS}")
        B = env.num_envs
        self.kind, self.lag = kind, float(env.law["belief_lag"])
        self.ring = None if kind == "lagged" else np.tile(env.base, (B, RING, 1))
        self.t, self.q = np.zeros((B, 6)), np.zeros((B, 6))  # each drive's latest sample before this step
        self.cur = env.ring

    def reset(self, env, idx) -> None:
        """Envs idx: the encoders' reset (a read of the start pose at t 0, rl/encoder.py), the belief from it."""
        env.enc.reset(idx, env.q[idx], env.rng)
        self.t[idx], self.q[idx] = 0.0, env.enc.quantize(env.q[idx])
        if self.ring is not None:
            self.ring[idx] = env.base

    def view(self, env) -> float:
        """The lag expose reads `cur` (the ring it reads) at: after the step's drive (its samples in env.enc), before
        tick0 moves on."""
        if self.ring is None:
            self.cur = env.ring
            return self.lag
        enc, rows = env.enc, np.arange(env.num_envs)[:, None]
        ok = enc.rs >= 0
        ts, qs = np.where(ok, enc.ts, -np.inf), enc.quantize(enc.qs)
        for j in range(env.per):
            tau = (env.tick0 + j) * env.tick
            c = np.where(ts <= tau[:, None, None] + 1e-12, ts, -np.inf)
            k = np.argmax(c, -1)[..., None]
            has = np.isfinite(np.take_along_axis(c, k, -1)[..., 0])
            t = np.where(has, np.take_along_axis(ts, k, -1)[..., 0], self.t)
            q = np.where(has, np.take_along_axis(qs, k, -1)[..., 0], self.q)
            if self.kind == "encoder_x":
                now = env.ring[rows[:, 0], np.floor((tau - self.lag) / env.tick + 1e-9).astype(np.int64) % RING]
                then = env.ring[rows, np.floor((t - self.lag) / env.tick + 1e-9).astype(np.int64) % RING]  # (B, 6, 6)
                q = q + np.einsum("kd,bkd->bk", env.jq, (now[:, None] - then) * SI)
            off = (q @ env.jx.T) / SI
            off[:, 3:5] -= env.ep.level
            self.ring[rows[:, 0], (env.tick0 + j) % RING] = env.base + off
        last = np.where(ok, enc.ts, -np.inf)
        k = np.argmax(last, -1)[..., None]
        got = np.isfinite(np.take_along_axis(last, k, -1)[..., 0])
        self.t = np.where(got, np.take_along_axis(enc.ts, k, -1)[..., 0], self.t)
        self.q = np.where(got, np.take_along_axis(qs, k, -1)[..., 0], self.q)
        self.cur = self.ring
        return 0.0
