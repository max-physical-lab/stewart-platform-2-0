"""A trained residual actor (G2 arm R, rl/catchres.py) as the host's Catch mode: the live host's SteerCatch with the residual on top.

Every host tick the planner (SteerCatch, unchanged) gives its pose p(t); every PER-th tick the actor (numpy, rl/catchtrain.py
actor.json: no torch at deploy) reads what the env's actor read (rl/catchobs.py, then rl/catchres.py AUX): the last H frames that
reached the host, decoded to world points through the host's belief of the plate (the env's expose3: balance/camera.py point), their
ages, its own last A actions, the setpoint held, the encoders' latest reads (host/host.py reads) and their ages, the planner's pose and
the residual. The setpoint p(t) + d(t) (d ramped over the step, eased out after the hand-off) is projected by the same shield
(catching/shield.py), moved no faster than the drives follow (catching/slew.py) and sent: all of that, and the planner's shadow Host, is
catching/filtered.py's FilteredCatch (`want`, `sent` are this mode's two hooks).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import catchobs as O, law as L
from .catchenv import POLICY_HZ, SPAN
from catching.filtered import FilteredCatch
from .catchres import EASE, next_d

PER = 800 // POLICY_HZ  # host ticks per decision (the 800 Hz host, the actor at POLICY_HZ)


class Actor:
    def __init__(self, path: Path):
        d = json.loads(Path(path).read_text())
        self.layers = [(np.array(W), np.array(b)) for W, b in d["layers"]]
        self.act, self.n_actor, self.res = d["act"], int(d["n_actor"]), d.get("res", "rate")

    def __call__(self, x: np.ndarray) -> np.ndarray:
        x = x[: self.n_actor]
        for i, (W, b) in enumerate(self.layers):
            x = W @ x + b
            if i < len(self.layers) - 1:
                x = np.tanh(x) if self.act == "tanh" else np.maximum(x, 0.0)
        return np.clip(x, -1.0, 1.0)


def residual_catch(actor_path: str, audit: bool = False) -> type:
    """A SteerCatch subclass driven by the actor at `actor_path` (a class: catching/trial.py setup builds the mode from it); `audit`:
    every sent pose checked against the shield and the table (stats["rl_shield_viol"], outside the timed part)."""

    class ResCatch(_ResCatch):
        ACTOR, AUDIT = actor_path, audit

    return ResCatch


class _ResCatch(FilteredCatch):
    ACTOR = ""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.actor = Actor(Path(self.ACTOR))
        self.lbase = np.asarray(L.load()["base"], float)
        self.z0 = self.z_off + self.spec.z_wait
        self.hist, self.acts = np.zeros((O.H, 8)), np.zeros((O.A, 6))
        self.d, self.d0, self.d1, self.u, self.p_last = np.zeros(6), np.zeros(6), np.zeros(6), self.wait.copy(), self.wait.copy()
        self.count = 0

    def frame(self, f, host) -> None:
        super().frame(f, host)
        if f.px is None or getattr(f, "d_px", None) is None or not f.d_px > 0:
            return
        R, _ = host.belief(f.t)
        w = self.cam.point(f.px, f.d_px, self.r, R)
        self.hist[:-1] = self.hist[1:]
        self.hist[-1] = f.t, f.ready, f.px[0], f.px[1], f.d_px, w[0], w[1], w[2]

    def _obs(self, t: float, host) -> np.ndarray:
        o = np.zeros((1, O.ACTOR + O.CRITIC), np.float32)
        reads = host.reads(t, self.lbase)
        enc, age = (np.zeros(6), np.full(6, 1.0)) if reads is None else (np.asarray(reads[0], float), np.asarray(reads[1], float))
        h = self.hist.copy()
        h[h[:, 1] > t + 1e-12] = 0.0  # (only frames that have reached the host by now)
        O.actor(o, h[None], np.array([t]), self.acts[None], ((self.u - self.wait) / SPAN)[None], (enc / SPAN)[None], age[None], self.z0)
        aux = np.concatenate([(self.p_last - self.wait) / SPAN, self.d / SPAN])
        return np.concatenate([o[0, :O.ACTOR].astype(np.float64), aux])


    def want(self, p: np.ndarray, t: float, host) -> np.ndarray:
        j = self.count % PER
        if j == 0:
            a = self.actor(self._obs(t, host))
            self.acts[:-1], self.acts[-1] = self.acts[1:], a
            self.d0 = self.d
            self.d1 = next_d(self.d, a, self.actor.res, POLICY_HZ)
        w = 1.0
        if self.handed is not None:
            u = min(max((t - self.handed) / EASE, 0.0), 1.0)
            w = 1.0 - u * u * (3 - 2 * u)
        return p + w * (self.d0 + (self.d1 - self.d0) * ((j + 1) / PER))

    def sent(self, p: np.ndarray, out: np.ndarray) -> None:
        if self.count % PER == PER - 1:
            self.d, self.u, self.p_last = out - self.shield.project1(p)[0], out.copy(), p.copy()  # (rl/catchres.py's anti-windup)
        self.count += 1
