"""G0 cost: the RL model's physics stage (rl/env.py: one `mujoco.rollout` of 16 sub-steps a 100 Hz env-step over the
batch) with a Catch-like ball, and what each impact fix adds, µs per env-step on one thread.

The plate held at the law's base; each env's ball dropped from H (m above the plate, uniform), at |v_h| ≤ VH_MAX in a
random direction, over the plate within R0 mm; dropped again once it is off the plate, under it, or after EPISODE s.
Modes:
- balance: the ball resting on the plate (rl/env.py's Balance: the physics stage's reference);
- catch: the drops, the env's model as built;
- ev: + the event map: after each rollout the sub-steps are scanned (vectorized) for a step that closes the gap at an
  approach > V_EVENT; such an env is rewound to that step's start, given the Routh–Coulomb impulse, and rolled on
  for the chunk's rest (repeated while any remains);
- fine: + adaptive sub-steps: an env with such an impact in its chunk re-rolls the whole chunk on the 16-sub-step
  model (8× the steps; balance/hit.py's way, costed without the Hertz spring, which is free).

    SP2_LOCAL=1 sh tools/rtf.sh uv run python -m rl.impactbench --law <law.json> [--envs 256] [--chunks 400]
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import mujoco
import numpy as np
from mujoco import rollout  # pyright: ignore[reportAttributeAccessIssue]  # the typings/ stubs lack mujoco.rollout

from balance.ball import BALLS

from . import model as RM

H = (0.05, 2.0)
VH_MAX, R0, EPISODE = 0.1, 60.0, 4.0  # v_h small: the ball keeps bouncing on the plate (an upper share of impacts)
V_EVENT = 0.05
SUB, FINE = 16, 8  # sub-steps a 100 Hz env-step (8 host ticks × SUBSTEPS 2); the fine model's factor


class Bench:
    def __init__(self, law: dict, ball: str, envs: int, nthread: int, seed: int = 0):
        lw = {**law, "ball": ball}
        self.b = BALLS[ball]
        self.m, self.mf = RM.build(lw), RM.build(lw, substeps=2 * FINE)
        m = self.m
        self.B, self.rng = envs, np.random.default_rng(seed)
        self.runner = rollout.Rollout(nthread=nthread)
        self.datas = [mujoco.MjData(m) for _ in range(nthread)]
        self.datas_f = [mujoco.MjData(self.mf) for _ in range(nthread)]
        d = mujoco.MjData(m)
        d.qpos[:] = RM.home_qpos(m, law["base"])
        mujoco.mj_forward(m, d)
        self.sspec = mujoco.mjtState.mjSTATE_FULLPHYSICS
        self.tmpl = np.empty(mujoco.mj_stateSize(m, self.sspec))
        mujoco.mj_getState(m, d, self.tmpl, self.sspec)
        self.cspec = int(mujoco.mjtState.mjSTATE_CTRL)
        self.U = np.tile(d.qpos[:6], (envs, SUB, 1))
        self.U = np.concatenate([self.U, np.zeros((envs, SUB, 6))], -1)
        self.Uf = np.repeat(self.U, FINE, axis=1)
        self.S = np.tile(self.tmpl, (envs, 1))
        self.st = np.empty((envs, SUB, len(self.tmpl)))
        pl = law["plate"]
        self.center, self.top = np.asarray(pl["center"]) * 1e-3, pl["top"] * 1e-3
        self.base = np.asarray(law["base"], float)
        self.nq, self.age = m.nq, np.zeros(envs)
        self.h = m.opt.timestep
        self.impacts = 0

    # -- state rows: [time, qpos (plate 6, ball 7), qvel (plate 6, ball 6), …] -----------------------------
    def drop(self, idx, resting=False):
        k = len(idx)
        if not k:
            return
        S = self.S
        S[idx] = self.tmpl
        rr, ph = R0 * np.sqrt(self.rng.uniform(0, 1, k)), self.rng.uniform(0, 2 * np.pi, k)
        h = np.zeros(k) if resting else self.rng.uniform(*H, k)
        p = self.center + self.base[:3] * 1e-3
        S[idx, 7] = p[0] + rr * np.cos(ph) * 1e-3
        S[idx, 8] = p[1] + rr * np.sin(ph) * 1e-3
        S[idx, 9] = p[2] + self.top + self.b.radius + h
        S[idx, 10:14] = [1, 0, 0, 0]
        if not resting:
            vh, dirn = self.rng.uniform(0, VH_MAX, k), self.rng.uniform(0, 2 * np.pi, k)
            da = 1 + self.nq + 6
            S[idx, da], S[idx, da + 1] = vh * np.cos(dirn), vh * np.sin(dirn)
        self.age[idx] = 0

    def frame(self, X):
        """Per row of states X (…, n): the plate normal n, the ball's gap and its normal velocity relative to the plate."""
        q, v = X[..., 1:1 + self.nq], X[..., 1 + self.nq:]
        yw, pt, rl = q[..., 3], q[..., 4], q[..., 5]
        cy, sy, cp, sp, cr, sr = np.cos(yw), np.sin(yw), np.cos(pt), np.sin(pt), np.cos(rl), np.sin(rl)
        n = np.stack([cy * sp * cr + sy * sr, sy * sp * cr - cy * sr, cp * cr], -1)  # R[:, 2] of Rz·Ry·Rx
        o = self.center + q[..., 0:3]
        rel = q[..., 6:9] - o
        gap = (rel * n).sum(-1) - self.top - self.b.radius
        ay = np.stack([-sy, cy, 0 * cy], -1)
        ax = np.stack([cy * cp, sy * cp, -sp], -1)
        w = v[..., 3:4] * np.array([0, 0, 1.0]) + v[..., 4:5] * ay + v[..., 5:6] * ax
        vp = v[..., 0:3] + np.cross(w, rel)
        vn = ((v[..., 6:9] - vp) * n).sum(-1)
        return n, gap, vn, vp, w

    def routh(self, X):
        """X (k, n) states at an impact step's start -> the ball's velocity and spin after the Routh–Coulomb impulse."""
        b = self.b
        n, _, _, vp, w_pl = self.frame(X)
        v, wb = X[:, 1 + self.nq + 6:1 + self.nq + 9], X[:, 1 + self.nq + 9:1 + self.nq + 12]  # ball spin: local ≈ world
        vr, wr = v - vp, wb - w_pl
        vn = (vr * n).sum(-1, keepdims=True)
        s = vr - vn * n + np.cross(wr, -b.radius * n)
        P = -b.k / (1 + b.k) * s
        cap = b.mu * (1 + b.restitution) * np.abs(vn)
        mag = np.linalg.norm(P, axis=-1, keepdims=True)
        P *= np.minimum(1.0, cap / np.maximum(mag, 1e-12))
        X[:, 1 + self.nq + 6:1 + self.nq + 9] = v + P - (1 + b.restitution) * vn * n
        X[:, 1 + self.nq + 9:1 + self.nq + 12] = wb + np.cross(-b.radius * n, P) / (b.k * b.radius ** 2)

    def events(self, S0, idx, start):
        """(env, sub-step) of the first impact step at or after `start` (per env of idx) in the chunk rolled from S0."""
        X = np.concatenate([S0[idx, None], self.st[idx, :-1]], 1)
        _, gap, vn, _, _ = self.frame(X)
        hit = (vn < -V_EVENT) & (gap + vn * self.h < 0) & (np.arange(SUB) >= start[:, None])
        any_ = hit.any(1)
        return idx[any_], hit[any_].argmax(1)

    def roll(self, m, datas, S, U, nstep, out):
        kw = {"control_spec": self.cspec, "skip_checks": True, "nstep": nstep, "state": out}
        if len(datas) > 1:  # rl/env.py's: the pool with threads, the plain call on one
            self.runner.rollout([m] * len(S), datas, S, U, **kw)
        else:
            rollout.rollout([m] * len(S), datas[0], S, U, **kw)

    def chunk(self, mode: str):
        S0 = self.S.copy()
        self.roll(self.m, self.datas, S0, self.U, SUB, self.st)
        if mode in ("ev", "fine"):
            env, j = self.events(S0, np.arange(self.B), np.zeros(self.B, int))
            self.impacts += len(env)
            if mode == "fine" and len(env):
                stf = np.empty((len(env), SUB * FINE, len(self.tmpl)))
                self.roll(self.mf, self.datas_f, S0[env], self.Uf[env], SUB * FINE, stf)
                self.st[env] = stf[:, FINE - 1::FINE]
            while mode == "ev" and len(env):  # rewind to the impact step's start, map, roll on; again for a later impact
                X = np.where((j == 0)[:, None], S0[env], self.st[env, np.maximum(j - 1, 0)])
                self.routh(X)
                for jj in np.unique(j):
                    sel, n = env[j == jj], SUB - jj
                    sub_st = np.empty((len(sel), n, len(self.tmpl)))
                    self.roll(self.m, self.datas, X[j == jj], self.U[sel, :n], n, sub_st)
                    self.st[sel, jj:] = sub_st
                env, j = self.events(S0, env, j + 1)
        self.S = self.st[:, -1].copy()
        self.age += SUB * self.h
        if mode != "balance":
            _, gap, _, _, _ = self.frame(self.S)
            q = self.S[:, 1:1 + self.nq]
            off = np.hypot(*(q[:, 6:8] - self.center[:2]).T) > 0.12
            self.drop(np.flatnonzero(off | (gap < -0.01) | (self.age > EPISODE)))

    def run(self, mode: str, chunks: int, warm: int = 50) -> dict:
        self.drop(np.arange(self.B), resting=mode == "balance")
        self.age[:] = self.rng.uniform(0, EPISODE, self.B)
        for _ in range(warm):
            self.chunk(mode)
        self.impacts = 0
        t = time.perf_counter()
        for _ in range(chunks):
            self.chunk(mode)
        wall = time.perf_counter() - t
        n = self.B * chunks
        return {"mode": mode, "us_per_env_step": wall / n * 1e6, "impact_share": self.impacts / n}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--law", type=Path, required=True)
    ap.add_argument("--ball", default="golf")
    ap.add_argument("--envs", type=int, default=256)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--chunks", type=int, default=400)
    ap.add_argument("--modes", nargs="+", default=["balance", "catch", "ev", "fine"])
    a = ap.parse_args(argv)
    law = json.loads(a.law.read_text())
    for mode in a.modes:
        r = Bench(law, a.ball, a.envs, a.threads).run(mode, a.chunks)
        print(json.dumps({"ball": a.ball, "envs": a.envs, "threads": a.threads, **{k: round(v, 4) if isinstance(v, float) else v
                                                                                  for k, v in r.items()}}), flush=True)


if __name__ == "__main__":
    main()
