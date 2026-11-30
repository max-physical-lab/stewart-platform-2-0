"""The balancer's whole tilt cone certified as a region, not sampled: certify_cone(sp, home, c, cap) -> {ok,
cap_certified, worst, nodes, cells, assumed}. balance/envelope.py walks 72 azimuths and refines around the narrowest;
between azimuths it samples. Here every pose of the family
    x(θ, φ) = home + [c − R·c, roll, pitch, 0],  (roll, pitch) = kin/tilt.py toward(θ, φ),  0 ≤ θ ≤ cap, φ any
is inside the error ball of a pose the fast wall certified (space/project.py: a pose certified with a ball
of radius E in the measure m(d) = |d_xyz| + ρ·Σ|d_angle| covers every pose within E of it — m is a norm, so
this is climb's cover argument in two parameters).

The cover. On a cell [θ0, θ1] × [φ0, φ1], from the corner nearest a pose y (each corner owns its quadrant),
m(y − corner) ≤ (|c| + ρ)·(La·hθ + Lb·hφ), h the cell's half-widths (rad), along the straight path in (θ, φ)
(the cell is convex; m of a difference is at most the integral of its rate):
  pitch p = asin(sin θ cos φ), roll r with sin r·cos p = −sin θ sin φ; cos r·cos p = cos θ, |sin r|, |sin p|
  ≤ sin θ, so |∂p/∂θ| ≤ 1, |∂p/∂φ| ≤ tan θ, |∂r/∂θ| ≤ 1 + sin²θ/cos θ, |∂r/∂φ| ≤ tan θ·(1 + sin θ·tan θ);
  the plate turns by at most |ṗ| + |ṙ| (R = Ry(p)·Rx(r)), so c − R·c moves at most |c| times that;
so La = 2 + sin²θ1/cos θ1, Lb = tan θ1·(2 + sin θ1·tan θ1) (both grow with θ: θ1 bounds the cell). A cell
closes when its four corners pass with balls ≥ that radius; the ball each asks for is the least ladder
level that holds it (space/project.py ladder: e·2^k, k ≤ LADDER — the same balls as the sliders' ranges;
ASSUMED above e: their FORM is fitted at e and audited at 2e, 4e by space/climbaudit.py, not proven, and the
result says so in `assumed`), else the cell splits; a corner that
fails at the least ball a cell asks (e; own: 2e) fails its cell (worst: the lowest such, on this grid: a
search bound, not a proof that no grid covers it; a cell still open at DEPTH fails too, with no worst). cap_certified is cap where every cell closes; else the
θ0 of the lowest failing cell, floored to 0.01°, and certified again below it, until all close.

Each corner is checked from home on the platform's tracked branch (the family is continuous from home),
on the fast wall (FAST), so it is the verdict a Balance stream would get there."""

from __future__ import annotations

import math

import numpy as np

from space.project import LADDER, ladder
from space.space import FAST

from kin.tilt import tilt_pose

from .envelope import floor2

TH0, PH0 = 4, 8  # the first grid: θ in TH0 cells, φ in PH0 (then each split halves the side that asks more)
DEPTH = 24  # splits at most (one side halved each): a cell that still asks a ball below e there fails
BUDGET = 40_000  # corner checks one grid pass (`_cells`) may spend. A cap whose cells keep failing along a wall (the cap AT the walk's own
# boundary: its cells can never close) splits them down to DEPTH, hours of checks (golf 23.7° at e = −3: 14 h, 12 h CPU for one ball); the
# pass that runs out is NOT certified at that θ (never the unsafe side): the cap search lowers it, where a pass is seconds (22° in 16 s).

ASSUMED = ("balls above e (ladder 2e, 4e) rest on FORM fitted at e and audited at 2e, 4e (space/climbaudit.py), "
           "not proven: the same as the sliders' ranges")


def _rate(c, rho, t1):
    """(|c| + ρ)·La, ·Lb at θ ≤ t1 (rad): mm per rad of θ and of φ."""
    s, co = math.sin(t1), math.cos(t1)
    ta = s / co
    k = float(np.linalg.norm(c)) + rho
    return k * (2 + s * s / co), k * ta * (2 + s * ta)


class _Corners:
    """Each grid node's best certified ladder level (−1: fails at e), checked once per level from home."""

    def __init__(self, sp, home, c, P=None):
        """P: a platform already at home on its branch (catching/tiltreach.py walks it there), else a new one checked there."""
        self.L, self.home, self.c = ladder(sp), np.asarray(home, float), np.asarray(c, float)
        self.P = P if P is not None else sp.platform()
        if P is None and sp.check(self.P, self.home, FAST)["stop"]:
            raise ValueError("certify_cone: home is not on the fast wall")
        self.s0, self.got, self.checks = self.P.save(), {}, 0  # (θ, φ) -> (passed level ≥, failed level ≤)

    def passes(self, th, ph, k):
        """Whether the pose at (θ, φ) (rad) passes with the ball e·2^k."""
        key = (th, ph)
        ok, bad = self.got.get(key, (-1, LADDER + 1))
        if k <= ok:
            return True
        if k >= bad:
            return False
        self.P.restore(self.s0)
        self.checks += 1
        stop = self.L[k].check(self.P, tilt_pose(self.home, self.c, math.degrees(th), math.degrees(ph)), FAST)["stop"]
        self.got[key] = (k, bad) if stop is None else (ok, k)
        return stop is None


class OutOfBudget(Exception):
    """A grid pass spent BUDGET corner checks without closing or failing every cell: unknown, so not certified."""


def _cells(corners, e, rho, cap, own, phi=(0.0, 2 * math.pi, PH0), budget=None):
    """Every cell of [0, cap] × [φ0, φ1) (phi: (φ0, φ1, its first cells), default every azimuth) closed or failed ->
    (failed [(θ0, φ0, θ1, φ1)], cells closed); own: each pose's own error ball inside a corner's (the corner's ball
    holds the cover's reach plus e)."""
    f0, f1, nf = phi
    todo = [(cap * i / TH0, f0 + (f1 - f0) * j / nf, cap * (i + 1) / TH0, f0 + (f1 - f0) * (j + 1) / nf, 0)
            for i in range(TH0) for j in range(nf)]
    failed, closed, least = [], 0, 1 if own else 0  # least: the level every cell asks at least (own: > e)
    spent0, budget = corners.checks, BUDGET if budget is None else budget
    while todo:
        if corners.checks - spent0 > budget:
            raise OutOfBudget
        t0, p0, t1, p1, depth = todo.pop()
        la, lb = _rate(corners.c, rho, t1)
        need = la * (t1 - t0) / 2 + lb * (p1 - p0) / 2 + (e if own else 0.0)
        need *= 1 + 1e-9  # the float error of the bound (project.py's COVER margin)
        k = max(0, math.ceil(math.log2(need / e))) if need > e else 0
        corner = [(t, p) for t in (t0, t1) for p in (p0, p1)]
        ok = k <= LADDER and all(corners.passes(t, p, k) for t, p in corner)
        if ok:
            closed += 1
        elif k > least and depth < DEPTH and all(corners.passes(t, p, least) for t, p in corner):
            # a smaller cell asks a smaller ball, never below least: a corner failing there fails every cell it bounds
            if la * (t1 - t0) >= lb * (p1 - p0):  # split the side that asks more
                tm = (t0 + t1) / 2
                todo += [(t0, p0, tm, p1, depth + 1), (tm, p0, t1, p1, depth + 1)]
            else:
                pm = (p0 + p1) / 2
                todo += [(t0, p0, t1, pm, depth + 1), (t0, pm, t1, p1, depth + 1)]
        else:
            failed.append((t0, p0, t1, p1))
    return failed, closed


def certify_cone(sp, home, c, cap: float, own: bool = False) -> dict:
    """The tilt cone θ ≤ cap (deg) about pivot c (mm, the pose's frame) at home, every azimuth, on sp's fast
    wall (a Space with the error ball) -> {ok (cap itself), cap_certified (deg), worst (the lowest pose that
    fails at the least ball: {theta, push} deg, or None), nodes (corners checked), cells (closed: at cap_certified's run)}. own False: every pose
    of the cone inside a certified ball (a walk's guarantee, the envelope's: nominally feasible); True: every
    pose's own error ball inside one (each pose in the machine's motion space, as if it passed itself)."""
    if not 0 < cap < 90:
        raise ValueError("certify_cone: cap must be in (0°, 90°): the cover's rate grows as tan θ")
    if sp.err is None:
        raise ValueError("certify_cone: the fast wall's cover needs the error ball (a Space with err)")
    corners = _Corners(sp, home, c)
    return {**certify_sector(corners, sp.err, cap, own), "nodes": corners.checks, "assumed": ASSUMED}


def certify_sector(corners: _Corners, err: dict, cap: float, own: bool = False,
                   phi: tuple = (0.0, 2 * math.pi, PH0), res: float = 0.01) -> dict:
    """certify_cone's cap search on the azimuths [φ0, φ1) of phi (rad, and its first cells) with corners' poses, to
    `res` deg (certify_cone's 0.01) -> {ok, cap_certified, worst, cells}; corners are shared (catching/tiltreach.py: a
    cap per push sector, to 0.25°)."""
    e, rho, worst = err["e"], err["rho"], None
    fl = floor2 if res == 0.01 else (lambda t: math.floor(t / res + 1e-9) * res)
    tol = res * 1e-6  # (0.58 − 0.57 > 0.01 in floats: without it the search asks the same top for ever)
    lo, hi, top, closed = 0.0, float(cap), float(cap), 0  # lo certified, hi not (unless top == cap passes)
    while True:
        try:
            failed, n = _cells(corners, e, rho, math.radians(top), own, phi)
        except OutOfBudget:  # unknown at top: not certified there, and no failing pose to name
            failed, n = None, 0
            hi = top
            if hi - lo <= res + tol:
                return {"ok": False, "cap_certified": lo, "worst": worst, "cells": closed}
        if failed is None:
            pass
        elif not failed:
            lo, closed = top, n
            if top == cap or hi - lo <= res + tol:
                return {"ok": top == cap, "cap_certified": top, "worst": worst, "cells": n}
        else:
            bad = sorted((t, p) for f in failed for t in (f[0], f[2]) for p in (f[1], f[3])  # failing at the
                         if corners.got.get((t, p), (0, LADDER + 1))[1] <= int(own))  # least ball: the wall
            if bad and (worst is None or math.degrees(bad[0][0]) < worst["theta"]):
                worst = {"theta": math.degrees(bad[0][0]), "push": math.degrees(bad[0][1]) % 360}
            hi = min(top, math.degrees(bad[0][0])) if bad else top
            if hi - lo <= res + tol:
                return {"ok": False, "cap_certified": lo, "worst": worst, "cells": closed}
        nxt = fl((lo + hi) / 2) if hi - lo > 2 * res else lo + res if lo + res < hi else lo
        if nxt == top:  # no new θ to ask (the grid is exhausted): what is certified stands
            return {"ok": False, "cap_certified": lo, "worst": worst, "cells": closed}
        top = nxt
