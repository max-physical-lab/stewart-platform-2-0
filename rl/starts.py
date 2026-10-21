"""The episodes' disturbances, drawn as balance/montecarlo.py draws them, vectorized over the envs that start.

Kinds (equally likely, any direction; balance/scenarios.py's meanings):
- offset: let go at rest at r ≤ 90 mm (uniform over the disc);
- flick: centered, then at 0.2–0.6 s a kick of 200–600 mm/s (no spin: it slides, then rolls);
- push: centered, then from 0.2–0.6 s for 0.2–0.8 s a horizontal force on the ball's center, fixed
  in the world, sized to roll it at 300–800 mm/s² on a level plate, F = m(1+k)·accel;
- drop: from 10–40 mm above the plate at r ≤ 60 mm, each sideways velocity component within ±141 mm/s.
"""

from __future__ import annotations

import numpy as np

KINDS = ("offset", "flick", "push", "drop")


def _rot(roll_deg: np.ndarray, pitch_deg: np.ndarray) -> np.ndarray:
    """(k, 3, 3) pose_rotation(roll, pitch, 0)."""
    r, p = np.radians(roll_deg), np.radians(pitch_deg)
    cr, sr, cp, sp = np.cos(r), np.sin(r), np.cos(p), np.sin(p)
    z = np.zeros_like(r)
    return np.stack([np.stack([cp, sp * sr, sp * cr], -1), np.stack([z, cr, -sr], -1), np.stack([-sp, cp * sr, cp * cr], -1)], 1)


class Starts:
    def __init__(self, env, rng: np.random.Generator):
        self.env, self.rng = env, rng
        B = env.num_envs
        self.kind = np.zeros(B, np.int64)
        self.t_ev = np.full(B, np.inf)  # s: the flick's kick, the push's start
        self.hold = np.zeros(B)  # s
        self.kick = np.zeros((B, 3))  # m/s, world
        self.force = np.zeros((B, 3))  # N, world
        m = env.models[0]
        self.qa, self.da = 1 + env.ball_qadr, 1 + m.nq + env.ball_dadr

    def place(self, idx: np.ndarray, pose: np.ndarray) -> None:
        """Ball on the plate at `pose` (k, 6: mm, deg) for envs idx, and their disturbance drawn."""
        e, rng, k = self.env, self.rng, len(idx)
        kind = rng.integers(len(KINDS), size=k)
        ang = rng.uniform(0, 2 * np.pi, k)
        u = np.stack([np.cos(ang), np.sin(ang), np.zeros(k)], 1)
        R = _rot(pose[:, 3], pose[:, 4])
        rad = np.where(kind == 0, 90.0, np.where(kind == 3, 60.0, 0.0)) * np.sqrt(rng.uniform(size=k))
        h = np.where(kind == 3, rng.uniform(10, 40, k), 0.0)
        local = np.stack([rad * u[:, 0], rad * u[:, 1], e.top + e.rb + h], 1)
        world = e.center + pose[:, :3] + np.einsum("kij,kj->ki", R, local)
        S = e.S
        S[idx, self.qa:self.qa + 3] = world * 1e-3
        S[idx, self.qa + 3:self.qa + 7] = [1.0, 0, 0, 0]
        v = np.zeros((k, 3))
        v[kind == 3, :2] = rng.uniform(-141, 141, (int((kind == 3).sum()), 2))
        S[idx, self.da:self.da + 6] = 0.0
        S[idx, self.da:self.da + 3] = v * 1e-3
        d = np.einsum("kij,kj->ki", R, u)  # the plate's start direction, in the world
        d[:, 2] = 0
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        self.kind[idx] = kind
        self.t_ev[idx] = np.where((kind == 1) | (kind == 2), rng.uniform(0.2, 0.6, k), np.inf)
        self.hold[idx] = np.where(kind == 2, rng.uniform(0.2, 0.8, k), 0.0)
        self.kick[idx] = np.where((kind == 1)[:, None], d * rng.uniform(200, 600, k)[:, None] * 1e-3, 0.0)
        b = e.ball
        self.force[idx] = np.where((kind == 2)[:, None], d * (b.mass * (1 + b.k) * rng.uniform(300, 800, k) * 1e-3)[:, None], 0.0)

    def forces(self, U: np.ndarray, nu: int) -> None:
        """The pushes into the step's xfrc_applied columns (the ball body's force) over its substeps."""
        e = self.env
        col = nu + 6 * e.ball_body
        ns = U.shape[1]
        t = e.tick0[:, None] * e.tick + (np.arange(ns)[None, :] + 0.5) * (e.tick / e.sub)
        on = (t >= self.t_ev[:, None]) & (t < (self.t_ev + self.hold)[:, None]) & (self.kind == 2)[:, None]
        U[:, :, col:col + 3] = on[:, :, None] * self.force[:, None, :]

    def events(self) -> None:
        """The flicks due in the step just taken: the kick added to the ball's velocity."""
        e = self.env
        t1 = e.tick0 * e.tick
        due = (self.kind == 1) & (t1 >= self.t_ev) & (t1 - e.per * e.tick < self.t_ev)
        e.S[due, self.da:self.da + 3] += self.kick[due]
