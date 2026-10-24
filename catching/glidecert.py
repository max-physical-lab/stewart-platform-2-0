"""The glide home within the certified tilt (catching/tiltcap.py home.tilt): planned at the hand-off, guarded per tick.

After the hand-off the base glides home (catching/intercept.py) carrying Balance's tilt (capped at the glide's cap,
host/catch.py _glide_cap) and the glide's feedforward a/g. Clamped per tick to the table (tiltcap.fit) alone, the tilt
stepped where the cap does between cells: 45 ticks a trial and limit:speed (16–20 krpm asked) in 359 of 1536 trials
(4cda8a61, docs/catching-frontier.md §2). So the glide's path is read once, at the hand-off, every DT: the cap toward
any push at the base there and over the pivot's sideways sweep (the envelope g, tiltcap.py: what the tick's guard allows),
the feedforward's own tilt there; where the
feedforward alone is past the cap it is scaled to it, and Balance gets what is left (cap − feedforward), both linear in
time between the samples: continuous, and within g along the base's path (the tick's fit, the same g, guards what the
samples miss: strictly downward, nothing is let go past it). The table proves 8° and no more: off home Balance never tilts past it. Only at
the certified home pose itself (tiltcap.at_home: x, y, z, home.balance's cone about Balance's pivot) Balance has its own
cap: the plan ramps up to it (≤ RATE) from the sample the base arrives, no switch."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from . import nbpath
from .tiltcap import TOL, at_home, cap1, envelope, fit, lean1, smooth1

DT = 0.01  # s between the glide's samples (one lookup at the hand-off, on the tick: ~1 ms; the tick's fit between)
LEVELS = np.arange(1.0, 8.01, 1.0)  # deg: the tilt levels tried for each sample (the table's ceiling, 8°, the last)
RATE = 60.0  # deg/s the glide's cap may change at most (J_GLIDE's tilt rate, catching/intercept.py: no step in a tick)
DISK = 6  # points of the pivot's sideways sweep read (_levels)
RISE_T = 0.08  # s the tick guard takes to let go of a clamp (its ceiling rises 1/RISE_T a second)
HOME_HOLD = 0.03  # s the base has been at the home pose before the plan lets Balance's own cap in (the tick sees the base LAG, 5.5 ms, before the
# setpoint the plan is read at: a ramp that started at the sample the base arrived was past g for 6 ticks, 0.4°)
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
        home = np.atleast_1d(at_home(base))
        k = round(HOME_HOLD / DT)
        held = np.array([home[max(0, i - k):i + 1].all() for i in range(len(home))])  # (arrived HOME_HOLD ago)
        c = under(np.where(held, full, self._levels(base)), RATE * DT)  # (home.balance's: Balance's cap, ramped in)
        ff = np.degrees(np.arcsin(np.clip(np.hypot(X[2], Y[2]) / 9810.0, 0.0, 0.2)))
        scale = np.clip(c / np.maximum(ff, 1e-9), 0.0, 1.0)
        self.glide_cert = (ts, c - ff * scale, scale)

    def _levels(self, base: np.ndarray) -> np.ndarray:
        """The largest of LEVELS (the table's 1–8°) whose pivot sweep stays where g allows it (toward any push), 0 if
        none, per base: Balance tilting θ about its pivot c moves the pose's origin by c − R·c, |c|·sin θ sideways: g
        at the base and DISK points of that circle. A bisection over the levels (4 lookups, each asking only whether
        g ≥ the level: the lookup stops there). Nothing past 8°: the table proves no more (Balance's 10.7° off home,
        11 mm from the base, was past what it read there: f3b17e0d)."""
        cz = float(np.linalg.norm(getattr(self.balance.policy, "c", np.zeros(3))))
        ang = np.arange(DISK) * 2 * math.pi / DISK
        n = len(base)
        lo, hi = np.zeros(n, int), np.full(n, len(LEVELS))  # (the answer, as a count of levels, in [lo, hi])
        while (lo < hi).any():
            mid = (lo + hi + 1) // 2
            lev = LEVELS[np.maximum(mid, 1) - 1]
            r = cz * np.sin(np.radians(lev))  # (n,)
            off = np.zeros((DISK + 1, n, 6))
            off[1:, :, 0], off[1:, :, 1] = r * np.cos(ang)[:, None], r * np.sin(ang)[:, None]
            g = envelope((base[None] + off).reshape(-1, 6), many=True, reach=np.tile(lev, DISK + 1))
            ok = g.reshape(DISK + 1, n).min(axis=0) >= lev - 1e-9
            live = lo < hi
            lo, hi = np.where(live & ok, mid, lo), np.where(live & ~ok, mid - 1, hi)
        return np.where(lo > 0, LEVELS[np.maximum(lo, 1) - 1], 0.0)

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

    def _guard(self, t: float, pose: np.ndarray, base: np.ndarray, phase: str = "steer") -> tuple[np.ndarray, bool]:
        """tiltcap.fit (the envelope g) as the backstop of plans that keep to g themselves (tiltcap.within): strictly
        downward, the clamp's way back up limited to 1/RISE_T a second (a clamp that lets go in a tick steps the tilt
        twice). Stats: plan_over_<phase> (steer, glide), the ticks the pose asked was past g [ticks, the most by deg]
        (the plans' misses: a replan, the lag between the plan's samples and the tick); env_over, cert_over, the ticks the pose
        returned is past g, past the caps' certificate (tiltcap.caps) by TOL: 0 by construction, counted to show it."""
        t0, s0 = getattr(self, "_gs", (-1.0, 1.0))
        live = t - t0 <= RISE_GAP
        asked = pose
        pose, s, need = fit(pose, base, 1.0 if not live else min(1.0, s0 + (t - t0) / RISE_T))
        self._gs = (t, s)
        for key, p_, cap, tol, hit in ((f"plan_over_{phase}", asked, smooth1(asked) if need < 1.0 else 0.0, TOL, need < 1.0),
                                       ("env_over", pose, smooth1(pose) if s < 1.0 else 0.0, TOL, s < 1.0),
                                       ("cert_over", pose, cap1(pose) if s < 1.0 else 0.0, TOL, s < 1.0)):
            if hit and (excess := lean1(p_) - cap) > tol:
                over = self.stats.setdefault(key, [0, 0.0])
                over[0] += 1
                over[1] = max(over[1], excess)
        return pose, s < 1.0
