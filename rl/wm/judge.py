"""Judging the world-model actor in the env: fixed levels, the same draws for every policy, per env (an env plays its
episodes back to back for `steps`): its RMS of the ball off center over alive steps and its falls; paired differences
with a bootstrap CI. Two sets: SELECT (checkpoint choice) and REPORT (the numbers reported), never the same draws."""

from __future__ import annotations

import numpy as np

from ..dr import DRSpec
from ..env import PoseEnv
from ..teacher import Fixed
from .state import BALL_XY, state

SELECT = {"seed": 123, "d": 0.8}  # checkpoint selection
REPORT = {"seed": 99, "d": 0.5}  # the reported comparison (G2's eval levels)


def evaluate(law: dict, pol_of, seed: int, d: float, envs: int = 64, steps: int = 1000, obs_bias: bool = True,
             reward: dict | None = None, action: str = "delta") -> dict:
    env = PoseEnv(envs, law, dr=DRSpec(), seed=seed, teacher=Fixed(d), action=action, hold="foh", enc=False,
                  obs_bias=obs_bias, reward=reward)
    obs, _ = env.reset(seed=seed)
    pol = pol_of(env)
    e2, n, falls, ret = np.zeros(envs), np.zeros(envs), np.zeros(envs), np.zeros(envs)
    for _ in range(steps):
        obs, r, term, trunc, info = env.step(pol(obs))
        xy = state(env)[:, BALL_XY] * 100
        live = ~(term | trunc)
        e2, n = e2 + np.where(live, (xy ** 2).sum(1), 0.0), n + live
        falls, ret = falls + term, ret + r
        if "final_idx" in info and hasattr(pol, "reset"):
            pol.reset(info["final_idx"])
    rms = np.sqrt(e2 / np.maximum(n, 1))
    return {"rms_mm": float(np.sqrt(e2.sum() / max(float(n.sum()), 1.0))), "falls": int(falls.sum()), "return": float(ret.mean()),
            "per_env": {"rms": rms.round(3).tolist(), "falls": falls.astype(int).tolist(), "ret": ret.round(3).tolist()}}


def paired(a: dict, b: dict, key: str = "rms", n: int = 4000, seed: int = 0) -> dict:
    """a − b per env (same draws): mean, 95 % bootstrap CI, P(a < b)."""
    d = np.asarray(a["per_env"][key]) - np.asarray(b["per_env"][key])
    rng = np.random.default_rng(seed)
    boot = d[rng.integers(len(d), size=(n, len(d)))].mean(1)
    return {"mean": float(d.mean()), "ci": np.percentile(boot, [2.5, 97.5]).round(3).tolist(), "p_lower": float((d < 0).mean())}
