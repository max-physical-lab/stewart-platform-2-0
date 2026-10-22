"""A box of poses around home certified as a region (RL's action space): certify_box(sp, home, axes, limit) ->
{lo, hi, faces, nodes, cells}: every pose home + d, lo ≤ d ≤ hi on the chosen axes (the others at home), is
inside the error ball of a pose the fast wall certified (own: its own error ball is, as if it passed itself).

The cover. Poses are coordinates, so a pose y in a cell of half-widths h (mm, deg) is within
    m(y − corner) ≤ |h_xyz| + ρ·Σ h_angle·π/180
of the corner nearest it (m: space/project.py ball_measure, a norm; each corner owns its orthant of the cell),
and a cell closes when every corner was certified with a ball at least that (+ e, own). The balls are the
ladder's (space/project.py: e·2^k, k ≤ LADDER — ASSUMED above e: the fit FORM is audited at 2e and 4e by
space/climbaudit.py, not proven; the sliders' ranges rest on the same), each node checked once, from home on
the platform's tracked branch (P.solve walks there: the verdict is the pose's), the largest ball first.

The lattice. A base cell asks the largest ball: its half-widths split it between the position and the angles
in proportion to their axes (the split that fits the most volume in a ball of the measure). A cell that does
not close splits its axis of the largest term, to DEPTH; a corner whose best ball is below what any cell can
ask (e; own: 2e) fails every cell it bounds. Nodes are integer keys on the base lattice refined 2^DEPTH, so a
node met again (another cell, another face) is the same key: checked once.

The box grows from home's 2^n base cells: each face in turn takes the next layer of base cells, kept when all
of them close, else the face stops there and records the first failing node's stop at the least ball (what binds that face).
A face also stops at `limit`. Deterministic: the same space and arguments give the same box (lo, hi,
faces, cells; `nodes`, the checks paid, depends on how the work is split)."""

from __future__ import annotations

import itertools
import math

import numpy as np

from .kinematic import stop_text
from .project import LADDER, ladder
from .space import FAST

AXES = ("x", "y", "z", "roll", "pitch", "yaw")
LIMIT = (8.0, 8.0, 5.0, 15.0, 15.0)  # mm, deg on x y z roll pitch: the faces' caps. A box is a product, so translation
#   and tilt share the clearance: grown evenly to (25, 25, 25, 12, 12) the faces stopped at ±15.6 mm and pitch ±2.75°.
#   Balance's sustained authority is tilt (a = g·sinθ/(1+k)); translation buys a transient offset only. Of the
#   boxes T (3.2³ / 15²), A (these) and B (12, 12, 8 / 12²), each with its own drive fit and shrink, A and T label
#   80 % of 300 levels causally feasible (median margin 92.5 / 92.2 mm), the even box 54 % (49.7): rl/ chose A
DEPTH = 6  # splits of a base cell per axis at most (a base cell 64× finer: below e near any wall)
COVER = 1 + 1e-9  # the float error of the cover's bound (project.py's COVER margin)


def base(axes, e, rho, own=False):
    """Half-widths (mm, deg) of a base cell on these axes: the measure of its half-diagonal is the largest
    ball (e·2^LADDER, less e when own), shared between the position axes and the angle axes as their counts."""
    r = e * 2 ** LADDER - (e if own else 0.0)
    npos = sum(AXES.index(a) < 3 for a in axes)
    nang = len(axes) - npos
    hp = r * npos / len(axes) / math.sqrt(npos) if npos else 0.0
    ha = math.degrees(r * nang / len(axes) / (rho * nang)) if nang else 0.0
    return np.array([hp if AXES.index(a) < 3 else ha for a in axes]) / COVER ** 2


def need(h, axes, rho) -> float:
    """The cover's reach in a cell of half-widths h (mm, deg)."""
    pos = [h[i] for i, a in enumerate(axes) if AXES.index(a) < 3]
    ang = [h[i] for i, a in enumerate(axes) if AXES.index(a) >= 3]
    return (math.hypot(*pos) if pos else 0.0) + rho * math.radians(sum(ang))


class Nodes:
    """Each node's best certified ladder level (−1: none) and its stop at the least ball, checked once, from home."""

    def __init__(self, sp, home, axes, half, own):
        self.L, self.home, self.P = ladder(sp), np.asarray(home, float), sp.platform()
        self.idx = [AXES.index(a) for a in axes]
        self.step = 2 * half / 2 ** DEPTH  # one key unit (mm, deg)
        self.least = 1 if own else 0
        if sp.check(self.P, self.home, FAST)["stop"]:
            raise ValueError("certify_box: home is not on the fast wall")
        self.s0, self.got, self.checks = self.P.save(), {}, 0

    def pose(self, key):
        return pose_of(self.home, self.idx, self.step, key)

    def probe(self, key) -> tuple[int, str | None]:
        """A node's best ladder level and, at none (−1), its stop at the least ball; not kept (level keeps it)."""
        x, stop = self.pose(key), None
        for k in range(LADDER, self.least - 1, -1):
            self.P.restore(self.s0)
            self.checks += 1
            stop = self.L[k].check(self.P, x, FAST)["stop"]
            if stop is None:
                return k, None
        return -1, stop_text(stop)

    def level(self, key) -> int:
        if key not in self.got:
            self.got[key] = self.probe(key)
        return self.got[key][0]


def pose_of(home, idx, step, key):
    """The pose at an integer node key (the base lattice refined 2^DEPTH; step: one key unit per axis)."""
    x = np.array(home, float)
    x[idx] += np.asarray(key) * step
    return x


def corners(k0, size) -> list:
    """A cell's 2^n corner keys, in the order close() reads them."""
    return [tuple(k0[i] + c[i] * size[i] for i in range(len(k0))) for c in itertools.product((0, 1), repeat=len(k0))]


def enough(levels, h, axes, e, rho, own) -> bool:
    """Whether corners at these ladder levels cover a cell of half-widths h (mm, deg)."""
    r = need(h, axes, rho) * COVER + (e if own else 0.0)
    return min(e * 2 ** v if v >= 0 else 0.0 for v in levels) >= r


def close(nodes: Nodes, lo, axes, e, rho, own) -> tuple[bool, int, object]:
    """Whether the base cell at integer corner lo (base units) closes -> (closed, cells, the failing key)."""
    one = 2 ** DEPTH
    todo, cells = [(tuple(int(v) * one for v in lo), (one,) * len(lo))], 0
    while todo:
        k0, size = todo.pop()
        h = np.asarray(size) * nodes.step / 2
        cs = corners(k0, size)
        levels = [nodes.level(c) for c in cs]
        if enough(levels, h, axes, e, rho, own):
            cells += 1
            continue
        bad = [c for c, v in zip(cs, levels) if v < nodes.least]
        if bad:
            return False, cells, bad[0]
        terms = [h[i] * (1.0 if AXES.index(a) < 3 else rho * math.pi / 180) if size[i] > 1 else -1.0
                 for i, a in enumerate(axes)]
        s = int(np.argmax(terms))
        if terms[s] < 0:
            return False, cells, None
        half = size[s] // 2
        a, b = list(size), list(k0)
        a[s] = half
        b[s] += half
        todo += [(k0, tuple(a)), (tuple(b), tuple(a))]
    return True, cells, None


class Closer:
    """Base cells -> [(closed, cells, why: the failing node's stop or None)] in order, up to the first failing
    one (certify_box's run protocol), one Nodes kept across calls."""

    def __init__(self, sp, home, axes, own):
        if sp.err is None:
            raise ValueError("certify_box: the cover needs the error ball (a Space with err)")
        self.axes, self.own, self.e, self.rho = tuple(axes), own, sp.err["e"], sp.err["rho"]
        self.half = base(axes, self.e, self.rho, own)
        self.nodes = Nodes(sp, home, axes, self.half, own)

    def __call__(self, cells) -> list:
        out = []
        for c in cells:
            ok, m, key = close(self.nodes, c, self.axes, self.e, self.rho, self.own)
            out.append((ok, m, None if ok else _why(self.nodes, key)))
            if not ok:  # a face stops at its layer's first failing cell: the rest are not asked
                break
        return out

    def checks(self) -> int:
        return self.nodes.checks


def certify_box(sp, home, axes=AXES[:5], limit=LIMIT, own=True, run=None) -> dict:
    """The box on `axes` around home, grown face by face to at most `limit` (mm, deg, per axis) ->
    {axes, lo, hi (mm, deg from home), faces: {"x-": stop or "limit", ...}, base (half-widths), own, nodes,
    cells}. run: base cells -> [(closed, cells, why)] in order up to the first failing one, and .checks() (space/boxrun.py spreads it over
    processes; default here, serially). A face's stop is its layer's first failing cell in order, so the box
    does not depend on how run splits the work."""
    if sp.err is None:
        raise ValueError("certify_box: the cover needs the error ball (a Space with err)")
    if not set(axes) <= set(AXES) or len(set(axes)) != len(axes) or len(limit) != len(axes):
        raise ValueError(f"certify_box: axes {axes} / limit {limit}: distinct axes of {AXES}, one limit each")
    half, n = base(axes, sp.err["e"], sp.err["rho"], own), len(axes)
    reach = [math.floor(limit[i] / (2 * half[i])) for i in range(n)]
    if min(reach) < 1:
        raise ValueError(f"certify_box: limit {limit} below one base cell {[round(2 * v, 3) for v in half]} on an axis")
    run = run or Closer(sp, home, axes, own)
    lo, hi, faces, cells = [-1] * n, [1] * n, {}, 0
    for ok, m, why in run(list(itertools.product(*[range(-1, 1)] * n))):  # home's own cells
        cells += m
        if not ok:
            raise ValueError(f"certify_box: a cell at home does not close ({why})")
    while len(faces) < 2 * n:
        for i, side in itertools.product(range(n), (-1, 1)):
            name = f"{axes[i]}{'-' if side < 0 else '+'}"
            if name in faces:
                continue
            if (hi[i] if side > 0 else -lo[i]) >= reach[i]:
                faces[name] = "limit"
                continue
            layer = hi[i] if side > 0 else lo[i] - 1
            got = run(list(itertools.product(*[range(lo[j], hi[j]) if j != i else [layer] for j in range(n)])))
            cells += sum(m for _, m, _ in got)
            if bad := [why for ok, _, why in got if not ok]:
                faces[name] = bad[0]
            elif side > 0:
                hi[i] += 1
            else:
                lo[i] -= 1
    inward = lambda v: math.copysign(math.floor(abs(v) * 1e4) / 1e4, v)  # noqa: E731  rounded into the box
    return {"axes": list(axes), "lo": [inward(lo[i] * 2 * half[i]) for i in range(n)],
            "hi": [inward(hi[i] * 2 * half[i]) for i in range(n)], "faces": faces,
            "base": [float(v) for v in half], "own": own, "nodes": run.checks(), "cells": cells}


def _why(nodes: Nodes, key) -> str:
    if key is None:
        return f"a cell still open at DEPTH {DEPTH}"
    return why(nodes.got[key][1], nodes.pose(key))


def why(stop: str, pose) -> str:
    """A failing node's stop, where."""
    return f"{stop} at {[round(float(v), 3) for v in pose]}"
