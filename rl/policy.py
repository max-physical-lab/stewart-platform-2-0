"""A trained actor as the host's RL mode: host/modes.py Balance with the actor as its policy, the same on the real host.

The actor (numpy, no torch at deploy: rl/sb3.py actor_weights) decides at POLICY_HZ from what the env's actor
sees (rl/obs.py): the host's filter estimate, the last H frames that reached the host (their readings, stamps,
arrival), its own last A executed actions, the encoders' pose and read ages (`see`: host/modes.py Balance hands
it the host's latest reads). Each decision a ∈ [−1, 1]⁶ is the shield's: clipped to the action
box, the setpoint base + a·BOX held until the next (Balance adds the base). The host's safety on top
(deployment: project() per tick, host/wallgate.py) is the host's, not the actor's. Order as the env's: the
decision every `per`-th tick from the estimate the host has just predicted to it.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import pivot
from .obs import ACTOR, A, H, actor as actor_obs
from .region import DELTA_BOX, INTERIM, box as region_box, box_of, setpoint, unit


def expo(a: np.ndarray, p: float = 1.0) -> np.ndarray:
    """The action's expo curve sign(a)·|a|^p (p > 1: fine resolution near 0, the full range at ±1; RC-transmitter
    expo): the same exploration σ is a small jitter in calm states. p 1: the identity."""
    return a if p == 1.0 else np.sign(a) * np.abs(a) ** p  # (here, not rl/region.py: the fit's import closure stamps the law)


class Actor:
    def __init__(self, layers: list[tuple[np.ndarray, np.ndarray]], act: str = "tanh", law: str | None = None, out: str = "clip",
                 box=None, hz: int = 100, hold: str = "zoh", enc: bool = True, action: str = "pose", tilt: dict | None = None,
                 expo: float = 1.0, obs_bias: bool = True, pivot=None):
        """law: the stamp of the RL law it was trained on (rl/law.py); out: the head's squashing, "clip" (PPO's mean,
        clipped by the env) or "tanh" (SAC's deterministic action)."""
        self.layers, self.act, self.law, self.out = layers, act, law, out
        self.box = region_box().copy() if box is None else np.asarray(box, float)  # the region it was trained in (rl/region.py)
        self.hz, self.hold, self.enc = int(hz), hold, enc  # decision rate, setpoint hold, encoders seen (rl/env.py ablations)
        self.action, self.tilt, self.expo = action, tilt, float(expo)  # its action family and expo (rl/env.py)
        self.obs_bias = obs_bias  # the filter's bias in its observation (rl/obs.py)
        self.pivot = None if pivot is None else np.asarray(pivot, float)  # its action frame's pivot (rl/pivot.py; None: pose)

    def env_kw(self) -> dict:
        """The rl/env.py PoseEnv arguments it was trained under (the benchmark plays it in the same env)."""
        return {"action": self.action, "tilt": self.tilt, "hold": self.hold, "policy_hz": self.hz, "enc": self.enc,
                "expo": self.expo, "obs_bias": self.obs_bias, "pivot_frame": self.pivot is not None}

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        x = obs[..., :self.layers[0][0].shape[1]]  # the actor's part (the env appends the critic's)
        for i, (W, b) in enumerate(self.layers):
            x = x @ W.T + b
            if i < len(self.layers) - 1:
                x = np.tanh(x) if self.act == "tanh" else np.maximum(x, 0.0)
        return np.tanh(x) if self.out == "tanh" else np.clip(x, -1.0, 1.0)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"law": self.law, "act": self.act, "out": self.out, "box": self.box.tolist(), "hz": self.hz,
                                    "hold": self.hold, "enc": self.enc, "action": self.action, "tilt": self.tilt, "expo": self.expo, "obs_bias": self.obs_bias,
                                    "pivot": None if self.pivot is None else self.pivot.tolist(), "layers": [[W.tolist(), b.tolist()] for W, b in self.layers]}))

    @classmethod
    def load(cls, path: Path) -> Actor:
        d = json.loads(Path(path).read_text())
        return cls([(np.array(W), np.array(b)) for W, b in d["layers"]], d["act"], d.get("law"), d.get("out", "clip"),
                   d.get("box", INTERIM.tolist()), d.get("hz", 100), d.get("hold", "zoh"),
                   d.get("enc", False), d.get("action", "pose"), d.get("tilt"), d.get("expo", 1.0), d.get("obs_bias", True), d.get("pivot"))  # older: interim, 100 Hz, held, no encoders

    def check(self, law: dict) -> Actor:
        """Refused unless trained on this law (the machine it will drive: rl/law.py's stamp)."""
        if self.law != law["inputs"]:
            raise RuntimeError(f"the actor was trained on law {self.law}, the machine's law is {law['inputs']}: retrain (rl.train)")
        if not np.array_equal(self.box, region_box()):
            raise RuntimeError(f"the actor was trained in the region {self.box.tolist()}, the shield's is {region_box().tolist()} (rl/region.py "
                               "REGION): retrain")
        if self.pivot is not None:  # the pivot frame (rl/pivot.py): the delta family's, about this machine's pivot
            if self.action != "delta":
                raise RuntimeError(f"a pivot-frame actor must be the delta family's, not {self.action!r}")
            if self.pivot.shape != (3,) or not np.allclose(self.pivot, pivot.of_law(law), atol=1e-9):
                raise RuntimeError(f"the actor's pivot {self.pivot.tolist()} is not the machine's {pivot.of_law(law).tolist()}: retrain")
        return self


class _KF:
    """One estimate in rl/obs.py actor's Batch shape."""

    def __init__(self, est: dict):
        ok = bool(est.get("ok"))
        self.ok = np.array([ok])
        self.x = np.zeros((1, 2, 3))
        self.P = np.zeros((1, 3, 3))
        if ok:
            self.x[0, :, 0], self.x[0, :, 1], self.x[0, :, 2] = est["pos"], est["vel"], est["bias"]
            self.P[0, 0, 0] = est["sigma"] ** 2


class RLPose:
    """host/modes.py Policy: (t, estimate) -> pose relative to the base (mm, deg); `attach(mode)` gives it the mode's frames."""

    FAMILIES = ("pose", "delta")

    def __init__(self, actor: Actor, rate: float, law: dict):
        """rate: the host's (Hz); law: the machine's (rl/law.py load): the actor is checked against it and the shield's
        region, always. It decides at its own hz and holds (or, "foh", ramps to) each setpoint as the env did."""
        if actor.action not in self.FAMILIES:
            raise RuntimeError(f"{type(self).__name__} deploys the {' and '.join(self.FAMILIES)} famil{'ies' if len(self.FAMILIES) > 1 else 'y'}; this actor's is {actor.action!r}"
                               " (rl/residual.py RLResidual: res; else an ablation)")
        box_of(law)  # the region's pivot is this ball's (rl/region.py)
        self.actor, self.per = actor.check(law), int(round(rate / actor.hz))
        self.mode, self.reads = None, None
        self.reset()

    def attach(self, mode) -> None:
        self.mode = mode

    def see(self, reads: tuple[np.ndarray, np.ndarray] | None) -> None:
        """The host's latest encoder reads: (their pose off the base (mm, deg), each drive's age (s)), or None."""
        self.reads = reads

    def reset(self, t: float | None = None) -> None:
        del t
        self.acts, self.count, self.target, self.start, self.goal = np.zeros((A, 6)), 0, np.zeros(6), np.zeros(6), np.zeros(6)

    def aux(self) -> np.ndarray | None:
        """rl/obs.py's aux view (12,): none in these families (rl/residual.py RLResidual's: the LQR's u)."""
        return None

    def obs(self, t: float, est: dict) -> np.ndarray:
        hist = np.zeros((1, H, 4))
        frames = [f for f in (self.mode.frames if self.mode is not None else []) if f.xy is not None and f.ready <= t][-H:]
        for j, f in enumerate(frames):
            hist[0, H - len(frames) + j] = f.t, f.ready, f.xy[0], f.xy[1]
        o = np.zeros((1, ACTOR), np.float32)
        enc = None
        if self.actor.enc:
            if self.reads is None:
                raise RuntimeError("the actor sees the encoders and the host gave it no reads (host/modes.py Balance: see)")
            enc = (unit(self.reads[0])[None], np.asarray(self.reads[1], float)[None])
        actor_obs(o, _KF(est), np.array([0]), hist, np.array([t]), self.acts[None], enc, self.actor.obs_bias,
                  None if (x := self.aux()) is None else x[None])
        return o

    def __call__(self, t: float, est: dict) -> np.ndarray:
        j = self.count % self.per
        if j == 0:
            a = expo(self.actor(self.obs(t, est).astype(np.float64))[0], self.actor.expo)
            c = self.actor.pivot
            if self.actor.action == "delta":  # off the encoders' pose, as rl/env.py: the executed action is the setpoint
                if self.reads is None:
                    raise RuntimeError("a delta actor sets off the encoders' pose and the host gave it no reads")
                a = np.clip(unit(self.reads[0]) + a * DELTA_BOX if c is None else
                            unit(pivot.delta(self.reads[0], a, DELTA_BOX * region_box(), c, region_box()))[0], -1.0, 1.0)

            self.acts[:-1], self.acts[-1] = self.acts[1:], a
            self.start, self.goal = self.target.copy(), setpoint(a)
        self.target = self.start + (self.goal - self.start) * ((j + 1) / self.per) if self.actor.hold == "foh" else self.goal
        self.count += 1
        return self.target
