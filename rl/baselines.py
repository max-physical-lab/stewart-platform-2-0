"""The benchmark's reference policies in the env's terms (observation → action), and the evaluation loop.

- Hold: the plate at the base, always (a = 0): what doing nothing gets;
- LQR: phase 1's Balancer itself (balance/control.py, its default ControlSpec: the LQR law with its slew, braking
  and cap wrappers), fed the env's own filter estimate each step and its pose turned into the action
  (pose − base)/BOX. The one place rl/ uses the LQR (docs/rl.md, the decoupling rule): a yardstick, never a
  part of the RL stack. Called at the policy rate (100 Hz) instead of every host tick: its integrator runs on
  the elapsed time, so the law is the same, sampled 8× coarser.
"""

from __future__ import annotations

import numpy as np

from .region import unit


class Hold:
    def __call__(self, obs: np.ndarray) -> np.ndarray:
        return np.zeros((len(obs), 6))

    def reset(self, idx) -> None:
        pass


class LQR:
    def __init__(self, env):
        from balance.control import Balancer, ControlSpec

        self.env, self.spec = env, ControlSpec()
        k = env.ball.k
        c = np.array([0.0, 0.0, env.top + (1 + k) * env.rb])  # the pivot (1 + k)·r above the plate top
        self.bal = [Balancer(k, c, self.spec) for _ in range(env.num_envs)]
        self.reset(np.arange(env.num_envs))

    def reset(self, idx) -> None:
        t = self.env.tick0 * self.env.tick
        for i in np.asarray(idx).tolist():
            self.bal[i].reset(float(t[i]))

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        del obs  # the Balancer reads the filter itself
        e, kf = self.env, self.env.kf
        out = np.zeros((e.num_envs, 6))
        t = e.tick0 * e.tick
        for i in range(e.num_envs):
            est = {"ok": bool(kf.ok[i]), "pos": kf.x[i, :, 0].copy(), "vel": kf.x[i, :, 1].copy(), "bias": kf.x[i, :, 2].copy(),
                   "sigma": float(np.sqrt(max(kf.P[i, 0, 0], 0.0)))}
            out[i] = unit(self.bal[i](float(t[i]), est))
        return np.clip(out, -1, 1)


def evaluate(env, policy, episodes: int, seed: int = 0) -> dict:
    """Run `policy` (obs → action, optional reset(idx)) until `episodes` episodes end: survival, mean margin,
    return, drive load, and every episode's row (the teacher's id, survived, margin) for the frontier."""
    obs, _ = env.reset(seed=seed)
    if hasattr(policy, "reset"):
        policy.reset(np.arange(env.num_envs))
    rows: list[dict] = []
    while len(rows) < episodes:
        obs, _, _, _, info = env.step(policy(obs))
        if "episode" in info:
            ep = info["episode"]
            if hasattr(policy, "reset"):
                policy.reset(info["final_idx"])
            for j in range(len(ep["id"])):
                rows.append({k: (v[j].item() if hasattr(v[j], "item") else v[j]) for k, v in ep.items()})
    rows = rows[:episodes]
    surv = np.array([r["survived"] for r in rows], float)
    return {"episodes": len(rows), "survival": float(surv.mean()), "margin_mean": float(np.mean([r["margin"] for r in rows])),
            "return": float(np.mean([r["ret"] for r in rows])), "load": float(np.mean([r["load"] for r in rows])), "rows": rows}
