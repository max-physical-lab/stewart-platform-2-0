"""The glide home within the certified tilt (catching/tiltcap.py home.tilt): planned at the hand-off, guarded per tick.

After the hand-off the base glides home (catching/intercept.py) carrying Balance's tilt (capped at the glide's cap,
host/catch.py _glide_cap) and the glide's feedforward a/g. Clamped per tick to the table (tiltcap.fit) alone, the tilt
stepped where the cap does between cells: 45 ticks a trial and limit:speed (16–20 krpm asked) in 359 of 1536 trials
(4cda8a61, docs/catching-frontier.md §2). So the glide's path is read once, at the hand-off, every DT: the cap toward
any push at the base there and over the pivot's sideways sweep (cap_any), the feedforward's own tilt there; where the
feedforward alone is past the cap it is scaled to it, and Balance gets what is left (cap − feedforward), both linear in
time between the samples: continuous, and within the table along the base's path (the tick's fit, the same conservative
cap, guards what the samples miss). The table proves 8° and no more: off home Balance never tilts past it. Only at
the certified home pose itself (tiltcap.at_home: x, y, z, home.balance's cone about Balance's pivot) Balance has its own
cap: the plan ramps up to it (≤ RATE) from the sample the base arrives, no switch."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from . import nbpath
from .tiltcap import TOL, at_home, cap1, cap_any, fit, lean1, smooth1

DT = 0.01  # s between the glide's samples (one lookup at the hand-off, on the tick: ~1 ms; the tick's fit between)
LEVELS = np.arange(1.0, 8.01, 1.0)  # deg: the tilt levels tried for each sample (the table's ceiling, 8°, the last)
RATE = 60.0  # deg/s the glide's cap may change at most (J_GLIDE's tilt rate, catching/intercept.py: no step in a tick)
DISK = 6  # points of the pivot's sideways sweep read (_levels)
RISE_T = 0.08  # s the tick guard takes to let go of a clamp (its ceiling rises 1/RISE_T a second)
FALL_T = 0.04  # s it takes to bring the tilt down to the caps from full (0: a step)
RISE_GAP = 0.05  # s without a guarded tick: the clamp's memory is gone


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
    stats: dict

    def _hand_off(self, t: float, host, est: dict) -> None:
        super()._hand_off(t, host, est)  # pyright: ignore[reportAttributeAccessIssue]
        gx, gy = self.glide_xy
        full = self._full()
        ts = np.arange(t, max(gx.t, gy.t, self.glide.t) + full / RATE + 2 * DT, DT)  # (on until the cap is back to full)
        X, Y, Z = vec(gx, ts), vec(gy, ts), vec(self.glide, ts)
        base = np.column_stack([X[0], Y[0], Z[0], np.zeros((len(ts), 3))])
        c = under(np.where(at_home(base), full, self._levels(base)), RATE * DT)  # (home.balance's: Balance's cap, ramped in)
        ff = np.degrees(np.arcsin(np.clip(np.hypot(X[2], Y[2]) / 9810.0, 0.0, 0.2)))
        scale = np.clip(c / np.maximum(ff, 1e-9), 0.0, 1.0)
        self.glide_cert = (ts, c - ff * scale, scale)

    def _levels(self, base: np.ndarray) -> np.ndarray:
        """The largest of LEVELS (the table's 1–8°) whose pivot sweep stays where the table allows it, 0 if none, per
        base: Balance tilting θ about its pivot c moves the pose's origin by c − R·c, |c|·sin θ sideways: the least
        cap toward any push over the base and DISK points of that circle (one lookup for all). Nothing past 8°: the
        table proves no more (Balance's 10.7° off home, 11 mm from the base, was past what it read there: f3b17e0d)."""
        cz = float(np.linalg.norm(getattr(self.balance.policy, "c", np.zeros(3))))
        ang = np.arange(DISK) * 2 * math.pi / DISK
        r = cz * np.sin(np.radians(LEVELS))  # (L,)
        off = np.zeros((len(LEVELS), DISK + 1, 6))
        off[:, 1:, 0], off[:, 1:, 1] = r[:, None] * np.cos(ang), r[:, None] * np.sin(ang)
        pts = base[None, None, :, :] + off[:, :, None, :]  # (L, DISK + 1, n, 6)
        sweep = cap_any(pts.reshape(-1, 6)).reshape(len(LEVELS), DISK + 1, len(base)).min(axis=1)  # (L, n)
        return np.where(sweep >= LEVELS[:, None] - 1e-9, LEVELS[:, None], 0.0).max(axis=0)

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
        """deg: Balance's own tilt cap (spec.tilt_max; home.balance certifies it at the home pose itself)."""
        return min(float(getattr(getattr(self.balance.policy, "spec", None), "tilt_max", LEVELS[-1])), 30.0)

    def _ff_scale(self, s: float) -> float:
        """The glide's feedforward tilt at time s as a share of a/g (catching/intercept.py _next)."""
        got = getattr(self, "glide_cert", None)
        return 1.0 if got is None else float(np.interp(s, got[0], got[2]))

    def _guard(self, t: float, pose: np.ndarray, base: np.ndarray) -> tuple[np.ndarray, bool]:
        """tiltcap.fit (the envelope g of the caps) with the clamp's rate limited both ways: up over RISE_T (a clamp that
        lets go in a tick steps the tilt twice) and down over FALL_T (a step of 0.2–1° in a tick asked the drives 3–24
        krpm, limit:speed: 27 of 864 fall trials; g itself falls 1°/mm of the plate's travel, past FALL_T's rate at
        0.2 m/s). Counted: stats env_over, the ticks the pose is past g while it falls, and cert_over, past the caps
        themselves (the certificate, tiltcap.caps: [ticks, the most by deg])."""
        t0, s0 = getattr(self, "_gs", (-1.0, 1.0))
        live = t - t0 <= RISE_GAP
        pose, s, need = fit(pose, base, 1.0 if not live else min(1.0, s0 + (t - t0) / RISE_T),
                            max(0.0, s0 - (t - t0) / FALL_T) if live else 0.0)
        self._gs = (t, s)
        if s > need + 1e-12:
            for key, cap in (("env_over", smooth1(pose)), ("cert_over", cap1(pose))):
                if (excess := lean1(pose) - cap) > (TOL if key == "cert_over" else 0.0):
                    over = self.stats.setdefault(key, [0, 0.0])
                    over[0] += 1
                    over[1] = max(over[1], excess)
        return pose, s < 1.0
