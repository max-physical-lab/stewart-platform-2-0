"""A trained residual actor (G2 arm R, rl/catchres.py) as the host's Catch mode: the live host's SteerCatch with the residual on top.

Every host tick the planner (SteerCatch, unchanged) gives its pose p(t); every PER-th tick the actor (numpy, rl/catchtrain.py
actor.json: no torch at deploy) reads what the env's actor read (rl/catchobs.py, then rl/catchres.py AUX): the last H frames that
reached the host, decoded to world points through the host's belief of the plate (the env's expose3: balance/camera.py point), their
ages, its own last A actions, the setpoint held, the encoders' latest reads (host/host.py reads) and their ages, the planner's pose and
the residual. The setpoint p(t) + d(t) (d ramped over the step, eased out after the hand-off) is projected by the same shield
(rl/shield.py) and sent. The planner runs on a shadow Host (books only, rl/catchplan.py's) that keeps its own poses: it reads frames
through the plate it commanded, as the env's planner does (rl/catchres.py), while the real host keeps what was sent. `stats["rl_tick_s"]` is
this wrapper's own wall time per tick (the actor and the shield), `poses` the sent tilted poses (catching/posecheck.py's sampling).
"""

from __future__ import annotations

import json
import math
import time
from collections import deque
from pathlib import Path

import numpy as np

from catching.steer import SteerCatch
from host.machine import RPM_MAX

from . import catchobs as O, law as L
from .catchenv import POLICY_HZ, SPAN
from .catchres import EASE, next_d
from .shield import Shield
from .shieldkern import work as shield_work
from .slew import guarded, limits as slew_limits, work as slew_work

PER = 800 // POLICY_HZ  # host ticks per decision (the 800 Hz host, the actor at POLICY_HZ)
TILT_KEEP, EVERY = 0.5, 4  # deg, ticks: the sent poses kept for the collision replay (catching/posecheck.py's defaults)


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


def violates(pose: np.ndarray, shield: Shield) -> bool:
    """A sent pose the shield would move again, or whose tilt is past the table's least-of-brackets cap."""
    from .shieldkern import cap_at, lean

    out, _ = shield.project1(pose)
    th, phi = lean(pose[3], pose[4])
    return bool(np.abs(out - pose).max() > 1e-6 or th > cap_at(pose[0], pose[1], pose[2], phi, *shield.env.args()) + 1e-6)


class _ResCatch(SteerCatch):
    ACTOR, AUDIT = "", False

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.actor = Actor(Path(self.ACTOR))
        lw = L.load()
        self.lbase = np.asarray(lw["base"], float)
        self.wait = self.base.copy()
        self.wait[2] = self.spec.z_wait
        self.shield = Shield(self.wait)
        self.slew, self.sws = slew_limits(lw, RPM_MAX), slew_work()  # the drives' feasibility after the shield, as the env's (rl/slew.py)
        self.lx, self.lv = self.wait.copy(), np.zeros(6)
        self.z0 = self.z_off + self.spec.z_wait
        self.hist, self.acts = np.zeros((O.H, 8)), np.zeros((O.A, 6))
        self.d, self.d0, self.d1, self.u, self.p_last = np.zeros(6), np.zeros(6), np.zeros(6), self.wait.copy(), self.wait.copy()
        self.count, self.kept = 0, 0
        from host.host import Host

        self.shadow = Host(json.loads((L.ASSETS / "rig.json").read_text()))  # the planner's books (its own poses)
        self.shadow.setpoint = None  # pyright: ignore[reportAttributeAccessIssue]  # Host's first tick reads None as "none yet"
        self.poses: list = []
        self.stats["rl_tick_s"] = deque(maxlen=20000)
        self.stats["rl_clip_ticks"] = self.stats["rl_shield_viol"] = 0

    def _shadow(self, host):
        sh = self.shadow
        if sh.setpoint is None:
            sh.setpoint = np.asarray(host.setpoint, float).copy()
        sh.t = host.t
        return sh

    def frame(self, f, host) -> None:
        super().frame(f, self._shadow(host))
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

    def pose(self, t: float, host) -> np.ndarray:
        sh = self._shadow(host)
        p = np.asarray(super().pose(t, sh), float)
        sh.setpoint = p.copy()
        sh._keep(t)
        t0 = time.perf_counter()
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
        want = p + w * (self.d0 + (self.d1 - self.d0) * ((j + 1) / PER))
        tgt, clip = self.shield.project1(want)
        self.stats["rl_clip_ticks"] += int(clip > 0)
        sh = self.shield
        if not hasattr(self, "_g"):
            self._g = (sh.args(), shield_work(), np.empty(7))
        args, ws, o7 = self._g
        guarded(tgt, self.lx, self.lv, 1.0 / (POLICY_HZ * PER), self.slew[0], self.slew[1], *args, ws, self.sws, o7)  # pyright: ignore[reportCallIssue]  # numba dispatcher
        out = o7[:6].copy()
        if j == PER - 1:
            self.d, self.u, self.p_last = out - self.shield.project1(p)[0], out.copy(), p.copy()  # (rl/catchres.py's anti-windup)
        self.count += 1
        if math.degrees(math.acos(min(1.0, math.cos(math.radians(out[3])) * math.cos(math.radians(out[4]))))) > TILT_KEEP:
            self.kept += 1
            if self.kept % EVERY == 0:
                self.poses.append(("res" if self.handed is None else "glide", [float(x) for x in out]))
        self.stats["rl_tick_s"].append(time.perf_counter() - t0)
        if self.AUDIT:
            self.stats["rl_shield_viol"] += violates(out, self.shield)
        return out
