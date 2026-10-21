"""A trained actor as the host's Balance policy (host/modes.py: (t, estimate) -> pose), the same on the real host.

The actor (numpy, no torch at deploy: rl/sb3.py actor_weights) decides at
100 Hz from what the env's actor saw: the host's filter estimate, the tilt
and its rate, its last action. Between decisions the tilt advances every
host tick under the held action with the Balancer's limits (rl/tilt.py),
and the pose is the Balancer's family about the ball's pivot. Order as the
env's (rl/kernels.py host_ticks): each tick the tilt advances with the held
action; on every `per`-th tick, after it, the next action is computed from
the estimate the host just predicted to that tick.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .tilt import LIFT, PER, SLEW, S_MIN, advance, pose_of


class Actor:
    def __init__(self, layers: list[tuple[np.ndarray, np.ndarray]], act: str = "tanh", law: str | None = None):
        self.layers, self.act, self.law = layers, act, law  # law: the stamp of the RL law it was trained on (rl/law.py)

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        x = obs[..., :self.layers[0][0].shape[1]]  # the actor's part (the env appends the critic's)
        for i, (W, b) in enumerate(self.layers):
            x = x @ W.T + b
            if i < len(self.layers) - 1:
                x = np.tanh(x) if self.act == "tanh" else np.maximum(x, 0.0)
        return np.clip(x, -1.0, 1.0)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"law": self.law, "act": self.act, "layers": [[W.tolist(), b.tolist()] for W, b in self.layers]}))

    @classmethod
    def load(cls, path: Path) -> Actor:
        d = json.loads(Path(path).read_text())
        if isinstance(d, list):  # the first format: tanh layers only, no stamp
            d = {"act": "tanh", "layers": d}
        return cls([(np.array(W), np.array(b)) for W, b in d["layers"]], d["act"], d.get("law"))

    def check(self, law: dict) -> Actor:
        """Refused unless trained on this law (the machine it will drive: rl/law.py's stamp)."""
        if self.law != law["inputs"]:
            raise RuntimeError(f"the actor was trained on law {self.law}, the machine's law is {law['inputs']}: retrain (rl.train)")
        return self


class RLBalancer:
    """Policy for host/modes.py Balance: (t, estimate) -> pose relative to the base (mm, deg)."""

    def __init__(self, actor: Actor, pivot_mm, cap_deg: float, per: int = PER, law: dict | None = None):
        """`law`: the RL law of the machine it drives (rl/law.py load); given, an actor trained on another is refused."""
        self.actor, self.c, self.per = (actor if law is None else actor.check(law)), np.asarray(pivot_mm, float), per
        self.cap_sin = float(np.sin(np.radians(cap_deg)))
        self.zero = np.zeros(6)
        self.reset()

    def reset(self, t: float | None = None) -> None:
        self.n, self.w, self.a = np.zeros(2), np.zeros(2), np.zeros(2)
        self.t, self.count = t, 0

    def obs(self, est: dict) -> np.ndarray:
        o = np.zeros(14)
        if est.get("ok"):
            o[0:2], o[2:4], o[4:6] = est["pos"] / 100, est["vel"] / 500, est["bias"] / 500
            o[6], o[7] = est["sigma"] / 10, 1.0
        o[8:10], o[10:12], o[12:14] = self.n / self.cap_sin, self.w / np.radians(SLEW), self.a
        return o

    def __call__(self, t: float, est: dict) -> np.ndarray:
        dt = 0.0 if self.t is None else t - self.t
        self.t = t
        s = float(np.hypot(*est["pos"])) if est.get("ok") else 0.0
        if dt > 0:
            advance(self.n, self.w, float(self.a[0]), float(self.a[1]), s, dt, self.cap_sin, SLEW, LIFT, S_MIN)
        self.count += 1
        if self.count % self.per == 0:
            self.a = self.actor(self.obs(est)[None].astype(np.float32).astype(np.float64))[0]
        return pose_of(float(self.n[0]), float(self.n[1]), self.c, self.zero, np.empty(6))
