"""Transitions for the world model: PoseEnv (delta, FOH, no encoders in the obs) driven by a behaviour policy plus
N(0, σ²) per action dimension (SuperMimic's collection noise 0.1), recorded step by step.

Behaviour: the LQR (rl/baselines.py, at the policy rate) expressed as a delta action, a = (its setpoint − the read)
/ DELTA_BOX, clipped (long, realistic episodes; the noise gives the coverage), or an actor (rl/policy.py Actor, delta).
`--action res`: the residual family (rl/residual.py: the Balancer at 800 Hz), behaviour the zero residual (lqr_native)
plus the noise.
Levels: fresh draws at difficulty d ~ U(d0, d1) (rl/disturb.py).

    uv run --group rl python -m rl.wm.collect -o design/out/rl/wm/train.npz --steps 4000 --seed 0 [--actor a.json]

Writes s (T + 1, B, S_DIM), a (T, B, 6) (the action as the env got it, before the shield), F (T, B, 3), ctx (T, B,
C_DIM), r, term, trunc (T, B): s[t + 1] of an env done at t is the next episode's first state (windows never cross).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from .. import law as L
from ..disturb import draw
from ..dr import DRSpec
from ..env import PoseEnv
from ..region import DELTA_BOX, unit
from .state import context, forcing, state


class Spread:
    """A teacher: fresh levels at difficulties U(d0, d1)."""

    def __init__(self, d0: float = 0.1, d1: float = 2.0, duration: float = 10.0):
        self.d0, self.d1, self.duration = d0, d1, duration

    def sample(self, k: int, rng: np.random.Generator):
        return draw(rng, k, rng.uniform(self.d0, self.d1, k), self.duration), np.full(k, -1)

    def report(self, ids, survived, margin, ret) -> None:
        del ids, survived, margin, ret


class Zero:
    """The zero residual: the residual family's Balancer alone (lqr_native)."""

    def __init__(self, env):
        self.n = env.num_envs

    def __call__(self, obs) -> np.ndarray:
        return np.zeros((self.n, 6))


class LQRDelta:
    """The LQR's setpoint as a delta action off the encoders' read."""

    def __init__(self, env):
        from ..baselines import LQR
        self.env, self.lqr = env, LQR(env)

    def reset(self, idx) -> None:
        self.lqr.reset(idx)

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        e = self.env
        read = unit(e.enc.pose(np.arange(e.num_envs), e.ep.level))
        return np.clip((self.lqr(obs) - read) / DELTA_BOX, -1.0, 1.0)


def collect(env: PoseEnv, policy, steps: int, sigma: float, rng: np.random.Generator) -> dict:
    B = env.num_envs
    obs, _ = env.reset(seed=int(rng.integers(1 << 31)))
    if hasattr(policy, "reset"):
        policy.reset(np.arange(B))
    s = np.empty((steps + 1, B, state(env).shape[1]), np.float32)
    out = {k: np.empty((steps, B, d), np.float32) for k, d in (("a", 6), ("F", 3), ("ctx", context(env).shape[1]))}
    r, term, trunc = (np.empty((steps, B), np.float32), np.empty((steps, B), bool), np.empty((steps, B), bool))
    s[0] = state(env)
    for t in range(steps):
        out["ctx"][t] = context(env)
        a = policy(obs) + sigma * rng.standard_normal((B, 6))
        out["a"][t] = a
        obs, r[t], term[t], trunc[t], info = env.step(a)
        out["F"][t] = forcing(env)
        s[t + 1] = state(env)
        if "final_idx" in info and hasattr(policy, "reset"):
            policy.reset(info["final_idx"])
    return {"s": s, **out, "r": r, "term": term, "trunc": trunc}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--envs", type=int, default=64)
    ap.add_argument("--steps", type=int, default=4000)
    ap.add_argument("--sigma", type=float, default=0.1)
    ap.add_argument("--d", type=float, nargs=2, default=[0.1, 2.0])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--law", type=Path, help="default design/out/rl/law.json")
    ap.add_argument("--actor", type=Path, help="a delta actor (default: the LQR as a delta action)")
    ap.add_argument("--action", choices=("delta", "res"), default="delta")
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    law = L.load(a.law, check=False) if a.law else L.load()
    env = PoseEnv(a.envs, law, dr=DRSpec(), seed=a.seed, teacher=Spread(*a.d), action=a.action, hold="foh", enc=False)
    if a.actor:
        from ..policy import Actor
        pol = Actor.load(a.actor)
    else:
        pol = LQRDelta(env) if a.action == "delta" else Zero(env)
    t0 = time.time()
    d = collect(env, pol, a.steps, a.sigma, np.random.default_rng(a.seed))
    a.o.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(a.o, **d, meta=json.dumps({"law": law["inputs"], "sigma": a.sigma, "d": a.d, "seed": a.seed,
                                                   "actor": str(a.actor) if a.actor else f"lqr-{a.action}", "action": a.action}))
    n = a.steps * a.envs
    print(json.dumps({"transitions": n, "env_steps_per_s": round(n / (time.time() - t0)), "episodes_ended": int((d["term"] | d["trunc"]).sum()),
                      "terminated": int(d["term"].sum()), "mean_r": float(d["r"].mean())}))


if __name__ == "__main__":
    main()
