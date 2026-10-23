"""The glide home within the certified tilt (catching/tiltcap.py home.tilt): planned at the hand-off, not clamped per tick.

After the hand-off the base glides home (catching/intercept.py) carrying Balance's tilt (capped at the glide's cap,
host/catch.py _glide_cap) and the glide's feedforward a/g. Clamped per tick to the table (tiltcap.fit), the tilt
stepped where the cap does between cells: 45 ticks a trial and limit:speed (16–20 krpm asked) in 359 of 1536 trials
(4cda8a61, docs/catching-frontier.md §2). So the glide's path is read once, at the hand-off, every DT: the cap toward
any push at the base there (cap_any), the feedforward's own tilt there; where the feedforward alone is past the cap it
is scaled to it, and Balance gets what is left (cap − feedforward), both linear in time between the samples: continuous,
and within the table along the base's path (the pivot's translation c − R·c, ~c·θ, is between nodes: the tick's fit
guards it). Within GLIDE_NEAR of home Balance has its own cap (home.balance): the plan ramps to it (≤ RATE), no switch."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from host.catch import GLIDE_NEAR

from . import nbpath
from .tiltcap import cap_any, top

DT = 0.01  # s between the glide's samples (one lookup at the hand-off, on the tick: ~1 ms; the tick's fit between)
LEVELS = np.arange(1.0, 8.01, 1.0)  # deg: the tilt levels tried for each sample (the table's ceiling, 8°, the last)
RATE = 60.0  # deg/s the glide's cap may change at most (J_GLIDE's tilt rate, catching/intercept.py: no step in a tick)
DISK = 6  # points of the pivot's sideways sweep read (_levels)


def vec(path, t: np.ndarray) -> np.ndarray:
    """(3, T) position, rate, acceleration of a catching/traj.py Path at times t (vectorized at)."""
    return nbpath.span(t, *path.packed(float(t[0])), *path.tail())


def under(c: np.ndarray, step: float) -> np.ndarray:
    """The largest profile ≤ c whose neighbours differ by ≤ step (a forward and a backward pass)."""
    c = np.array(c, float)
    for i in range(1, len(c)):
        c[i] = min(c[i], c[i - 1] + step)
    for i in range(len(c) - 2, -1, -1):
        c[i] = min(c[i], c[i + 1] + step)
    return c


class GlideCert:
    """The glide's tilt plan (InterceptCatch's glide: glide, glide_xy, balance, base, spec; SteerCatch._next sets _now)."""

    glide: Any
    glide_xy: Any
    balance: Any
    base: Any
    spec: Any
    _now: float

    def _hand_off(self, t: float, host, est: dict) -> None:
        super()._hand_off(t, host, est)  # pyright: ignore[reportAttributeAccessIssue]
        gx, gy = self.glide_xy
        full = self._full()
        ts = np.arange(t, max(gx.t, gy.t, self.glide.t) + full / RATE + 2 * DT, DT)  # (on until the cap is back to full)
        X, Y, Z = vec(gx, ts), vec(gy, ts), vec(self.glide, ts)
        base = np.column_stack([X[0], Y[0], Z[0], np.zeros((len(ts), 3))])
        c, got = self._levels(base)
        c = np.where(got >= top(), full, c)  # (the ceiling over Balance's full sweep: no bound but its own, tiltcap.fit)
        off = np.maximum(self.base[2] - base[:, 2], np.hypot(base[:, 0] - self.base[0], base[:, 1] - self.base[1]))
        c = under(np.where(off <= GLIDE_NEAR, full, c), RATE * DT)  # (home.balance's domain: its own cap; ramped in)
        ff = np.degrees(np.arcsin(np.clip(np.hypot(X[2], Y[2]) / 9810.0, 0.0, 0.2)))
        scale = np.clip(c / np.maximum(ff, 1e-9), 0.0, 1.0)
        self.glide_cert = (ts, c - ff * scale, scale)

    def _levels(self, base: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(the largest of LEVELS whose pivot sweep stays where the table allows it, 0 if none; the sweep's least cap at
        Balance's own cap, spec.tilt_max) per base: Balance tilting θ about its pivot c moves the pose's origin by
        c − R·c, |c|·sin θ sideways: the least cap toward any push over the base and DISK points of that circle (one
        lookup for all). The ceiling is no bound only where it holds over the sweep at Balance's own cap: at the 8°
        sweep alone, Balance tilted on to ~10.7° past it, 11 mm off the base where the table read 7.7° (the guard
        clamped 72–106 ticks, limit:speed: f3b17e0d, pingpong h1000 r120 vh500)."""
        cz = float(np.linalg.norm(getattr(self.balance.policy, "c", np.zeros(3))))
        levels = np.append(LEVELS, max(self._full(), LEVELS[-1]))
        ang = np.arange(DISK) * 2 * math.pi / DISK
        r = cz * np.sin(np.radians(levels))  # (L + 1,)
        off = np.zeros((len(levels), DISK + 1, 6))
        off[:, 1:, 0], off[:, 1:, 1] = r[:, None] * np.cos(ang), r[:, None] * np.sin(ang)
        pts = base[None, None, :, :] + off[:, :, None, :]  # (L, DISK + 1, n, 6)
        sweep = cap_any(pts.reshape(-1, 6)).reshape(len(levels), DISK + 1, len(base)).min(axis=1)  # (L + 1, n)
        ok = sweep[:-1] >= LEVELS[:, None] - 1e-9
        best = np.where(ok, LEVELS[:, None], 0.0).max(axis=0)
        return best, sweep[-1]

    def _rearm(self, t: float, z: float) -> None:
        super()._rearm(t, z)  # pyright: ignore[reportAttributeAccessIssue]
        self.glide_cert = None

    def _glide_cap(self, base) -> float:
        cap = super()._glide_cap(base)  # pyright: ignore[reportAttributeAccessIssue]
        got = getattr(self, "glide_cert", None)
        if got is None:
            return cap
        ts, bal, _ = got  # (the plan, continuous: a switch to the host's cap at GLIDE_NEAR stepped Balance's tilt where
        return min(cap, float(np.interp(getattr(self, "_now", ts[0]), ts, bal)))  # the cap held it: 1.4° in a tick)

    def _full(self) -> float:
        """deg: Balance's own tilt cap (spec.tilt_max; home.balance certifies it within GLIDE_NEAR of home)."""
        return min(float(getattr(getattr(self.balance.policy, "spec", None), "tilt_max", LEVELS[-1])), 30.0)

    def _ff_scale(self, s: float) -> float:
        """The glide's feedforward tilt at time s as a share of a/g (catching/intercept.py _next)."""
        got = getattr(self, "glide_cert", None)
        return 1.0 if got is None else float(np.interp(s, got[0], got[2]))
