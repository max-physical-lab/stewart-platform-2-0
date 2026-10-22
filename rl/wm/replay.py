"""The online loop's replay: the collector's steps as one contiguous stream per env (so k- and H-step windows span the
loop's iterations), capped at its newest `cap` steps; and the reward's terms beyond the collector's env (rl/reward.py
precision, speed, rate), recomputed from the stored states so the world model's reward head learns the run's objective
whatever reward the data was collected under (the residual family's rate is on the residual: clip(a_t) less the
state's last residual, rl/wm/state.py RES_R)."""

from __future__ import annotations

import numpy as np

from .state import BALL_XY, RES_R

KEYS = ("a", "F", "ctx", "r", "term", "trunc")
SP = slice(33, 39)  # the held setpoint (boxes) in the state: rl/env.py's executed action for the delta family


def extra(d: dict, w: dict, hz: float = 100.0, R: float = 140.0, res: bool = False) -> np.ndarray:
    """(T, B): −precision·(e/R)² − speed·|v|/1000 − rate·Σ(Δsetpoint)²/hz at each step, from s[t] → s[t + 1] (0 at an
    episode's end: s[t + 1] is the next episode's)."""
    xy = d["s"][..., BALL_XY] * 100
    e = np.linalg.norm(xy[1:], axis=-1)
    v = np.linalg.norm(xy[1:] - xy[:-1], axis=-1) * hz
    da = (((np.clip(d["a"], -1, 1) - d["s"][:-1, :, RES_R]) if res else (d["s"][1:, :, SP] - d["s"][:-1, :, SP])) ** 2).sum(-1)
    out = -w.get("precision", 0.0) * (e / R) ** 2 - w.get("speed", 0.0) * v / 1000.0 - w.get("rate", 0.0) * da / hz
    return np.where(d["term"] | d["trunc"], 0.0, out).astype(np.float32)


class Stream:
    def __init__(self, cap: int):
        self.cap, self.d = cap, None

    def append(self, chunk: dict) -> None:
        """A chunk whose first state is the stream's last (the collector's env runs on)."""
        if self.d is None:
            self.d = {k: v.copy() for k, v in chunk.items()}
        else:
            self.d = {"s": np.concatenate([self.d["s"], chunk["s"][1:]]),
                      **{k: np.concatenate([self.d[k], chunk[k]]) for k in KEYS}}
        n = len(self.d["r"]) - self.cap
        if n > 0:
            self.d = {"s": self.d["s"][n:], **{k: self.d[k][n:] for k in KEYS}}

    def tail(self, steps: int) -> dict:
        assert self.d is not None
        n = max(0, len(self.d["r"]) - steps)
        return {"s": self.d["s"][n:], **{k: self.d[k][n:] for k in KEYS}}
