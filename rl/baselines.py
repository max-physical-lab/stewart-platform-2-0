"""Reference policies in the env's own terms (obs → tilt-rate action), and the evaluation loop they share with PPO.

- hold: level, always (a = 0): what doing nothing gets;
- lqr: balance/control.py's law on the same observation: w = −K·[∫e, e, v, a + b] (K: `gains` of the
  default ControlSpec), the tilt's rate ṅ = w·(1+k)/g as the action (the env applies the Balancer's slew,
  θ̈ and cap limits). Not the full Balancer (no braking guard, no integral gate's dwell): a yardstick that
  says the env is balanceable with the host's information, not phase 1's exact numbers (those are the full
  machine's, rl/evaluate.py).
"""

from __future__ import annotations

import numpy as np

from balance.control import ControlSpec, gains
from balance.estimator import G_MM

from .env import BalanceEnv
from .tilt import SLEW


class Hold:
    def __call__(self, obs: np.ndarray) -> np.ndarray:
        return np.zeros((len(obs), 2))

    def reset(self, idx) -> None:
        pass


class LQR:
    def __init__(self, env: BalanceEnv, spec: ControlSpec = ControlSpec()):
        self.K, self.k, self.spec = gains(spec), env.ball.k, spec
        self.cap_sin, self.dt = env.cap_sin, 1.0 / 100
        self.ie = np.zeros((env.num_envs, 2))

    def reset(self, idx) -> None:
        self.ie[idx] = 0.0

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        ok = obs[:, 7] > 0.5
        p, v, b = obs[:, 0:2] * 100, obs[:, 2:4] * 500, obs[:, 4:6] * 500
        a = obs[:, 8:10] * self.cap_sin * G_MM / (1 + self.k)  # mm/s²: the tilt's ball acceleration
        band = np.hypot(*p.T) < self.spec.i_band
        self.ie += np.where((ok & band)[:, None], p * self.dt, 0.0)
        z = np.stack([self.ie, p, v, a + b])  # (4, B, 2)
        w = -np.einsum("i,ibj->bj", self.K, z)
        nd = w * (1 + self.k) / G_MM
        act = nd / np.radians(SLEW)
        return np.where(ok[:, None], act, -obs[:, 8:10])  # without an estimate: back to level


def evaluate(env: BalanceEnv, policy, episodes: int, seed: int = 0) -> dict:
    """Run `policy` (obs → action, optional reset(idx)) until `episodes` episodes end; their returns, lengths, falls."""
    obs, _ = env.reset(seed=seed)
    if hasattr(policy, "reset"):
        policy.reset(np.arange(env.num_envs))
    ret, ln = np.zeros(env.num_envs), np.zeros(env.num_envs, np.int64)
    rets, lens, falls, final_e, final_rms = [], [], 0, [], []
    last = np.zeros((env.num_envs, 50))  # mm: the true error over the last 0.5 s (balance/scenarios.py final_rms's window)
    while len(rets) < episodes:
        obs, r, te, tr, info = env.step(policy(obs))
        ret += r
        ln += 1
        done = np.flatnonzero(te | tr)
        true = obs[:, 14:16].astype(np.float64) * 100
        if len(done):
            true[done] = info["final_obs"][:, 14:16] * 100
        last[np.arange(env.num_envs), (ln - 1) % 50] = np.hypot(true[:, 0], true[:, 1])
        if len(done):
            if hasattr(policy, "reset"):
                policy.reset(done)
            fo = info["final_obs"]
            for j, i in enumerate(done.tolist()):
                rets.append(ret[i])
                lens.append(ln[i])
                falls += bool(te[i])
                if tr[i]:
                    final_e.append(float(np.hypot(*fo[j, 14:16] * 100)))
                    final_rms.append(float(np.sqrt(np.mean(last[i] ** 2))))
            ret[done], ln[done] = 0.0, 0
    n = len(rets)
    return {"episodes": n, "return": float(np.mean(rets)), "len_s": float(np.mean(lens)) / 100, "fall_rate": falls / n,
            "final_err_mm_median": float(np.median(final_e)) if final_e else None,
            "final_rms_mm_median": float(np.median(final_rms)) if final_rms else None}
