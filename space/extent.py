"""Extremes of the motion space: the largest value of
an objective over the poses reachable from zero (pose 0), by a pattern
search that slides along the boundary — a local optimum, so a lower bound
of the true extreme. From the current pose: push along the objective's
gradient while it improves; then for each pose coordinate and sign, slide h
along it and push again, keeping the one that ends highest (not the first:
stopping points on a boundary agree only to the walk's TOL, and a gain at
that level must not pick the branch the climb follows); when none does, the
same slides backing away from the objective too (along e_k·sign − ĝ: a
boundary that bulges across a slide stops a straight one within millimetres,
the L0 × L1 clamps' wall at y −43); when none of those does, h halves. Every move is a walk (space/space.py), so the optimum is
reached continuously from zero on the tracked IK branch, and the path to it
is kept (a pass with the meshes re-walks the kinematic optimum's path
before searching on its own). Generators: they yield after each walk.
"""

from __future__ import annotations

import os
import time

import numpy as np

from core.angle import DEG

UNIT = np.array([1, 1, 1, 0.5, 0.5, 0.5])  # mm, deg per step unit: h = 10 -> 10 mm, 5°
GAIN = 1e-3  # objective units per step unit: a move of h that gains less than GAIN·h is none
D = 1e-3  # numeric gradient step (units)


class AxisObjective:
    def __init__(self, axis: int, sign: int):
        self.axis, self.sign = axis, sign

    def value(self, P) -> float:
        return self.sign * float(P.last()[self.axis])

    def grad(self, P) -> np.ndarray:
        g = np.zeros(6)
        g[self.axis] = self.sign * UNIT[self.axis]
        return g


class CrankObjective:
    def __init__(self, leg: int, sign: int):
        self.leg, self.sign = leg, sign

    def value(self, P) -> float:
        return self.sign * float(P.last_q()[self.leg][0]) / DEG

    def grad(self, P) -> np.ndarray:
        """Per unit (D units apart); one-sided where the other side is out of reach."""
        s, p, f0 = P.save(), P.last(), self.value(P)
        out = np.zeros(6)
        for k in range(6):
            for d in (D, -D):
                q = p.copy()
                q[k] += d * UNIT[k]
                r = P.solve(q)
                P.restore(s)
                if r.ok:
                    out[k] = (self.sign * r.crank_deg[self.leg] - f0) / d
                    break
        return out


def here(space, P):
    """The `do` that runs calls one after another on this space and P. A `do` is a generator that runs the generator function `fn` once per
    entry of `calls`, each as fn(space, P, *args, **kw) from the platform state `state` -> [(its return value, the state it left)] in the
    calls' order. No call sees another, so space/pipeline.py has one that spreads them over processes; P is left anywhere."""

    def do(fn, state, calls, **kw):
        out = []
        for args in calls:
            P.restore(state)
            r = yield from fn(space, P, *args, **kw)
            out.append((r, P.save()))
        return out

    return do


def move(space, P, d, h, **walk):
    """Walk from P's pose toward d·h units (None: d is zero)."""
    n = np.linalg.norm(d)
    if n < 1e-12:
        return None
    res = yield from space.walk(P, P.last() + d / n * h * UNIT, **walk)
    yield
    return res


def push(space, P, obj, h, **walk):
    """Along the gradient while it improves (step doubling) -> (gained, the last walk's stop, the poses reached)."""
    gained, last, ends, s = False, None, [], h
    while s <= 1e3:
        before, v0 = P.save(), obj.value(P)
        res = yield from move(space, P, obj.grad(P), s, **walk)
        if not res or obj.value(P) <= v0 + GAIN * h:
            P.restore(before)
            break
        gained, last = True, res["stop"]
        ends.append(P.last())
        if res["stop"]:
            break  # at the boundary
        s *= 2
    return gained, last, ends


def slide(space, P, obj, k: int, sign: int, back: bool, h, **walk):
    """One slide from P's pose: h along pose coordinate k (back: also away from the objective, for a boundary that bulges across the
    slide and stops a straight one within mm), then push -> (value, stop, the poses reached); None where there is no such slide."""
    d = np.zeros(6)
    d[k] = sign
    if back:
        g = obj.grad(P)
        if np.linalg.norm(g) < 1e-12:
            return None
        d -= g / np.linalg.norm(g)
        if np.linalg.norm(d) < 1e-9:  # along the gradient's own axis: no slide
            return None
    slid = yield from move(space, P, d, h, **walk)
    mid = P.last()
    _, stop, ends = yield from push(space, P, obj, h, **walk)
    return (obj.value(P), stop or slid["stop"], [mid, *ends]) if slid else None


def climb(space, P, obj, h0: float = 10, hmin: float = 0.5, do=None, restart: dict | None = None, **walk):
    """Climb `obj` from P's pose -> {value, pose, stop, path} (path: the poses
    walked through, from the start). walk: options for every move (step,
    meshes). do: who runs the first push and each round's slides (`here`). P ends at the optimum."""
    do = do or here(space, P)
    path, best, stop = [P.last()], obj.value(P), None
    [((gained, first, ends), state)] = yield from do(push, P.save(), [(obj, h0)], **walk)
    P.restore(state)
    if gained:
        best, stop = obj.value(P), first
        path += ends
    h = h0
    while h >= hmin:
        while True:  # the best of every slide, not the first: a gain at the TOL level must not pick the branch
            if restart is not None:  # EXPERIMENT #949
                restart["passed"] = restart["passed"] or best > restart["beat"]
                cap = int(os.environ.get("SP2_CLIMB_GIVEUP", "0"))
                if cap and not restart["passed"] and restart["rounds"] >= cap:
                    return {"value": best, "pose": P.last(), "stop": stop, "path": path}
                restart["rounds"] += 1
                print(f"TRACE {type(obj).__name__} {getattr(obj, 'axis', getattr(obj, 'leg', '?'))} {obj.sign} h0 {h0} mesh_step {walk.get('step')} round {restart['rounds']} h {h} best {best:.3f} beat {restart['beat']:.3f} t {time.perf_counter():.1f}", flush=True)
            start, top = P.save(), None
            for back in (False, True):  # straight along a coordinate; else also backing away from the objective
                if back and top is not None:
                    break
                calls = [(obj, k, sign, back, h) for k in range(6) for sign in (1, -1)]
                for found, state in (yield from do(slide, start, calls, **walk)):
                    if found and found[0] > best + GAIN * h and (top is None or found[0] > top[0][0]):
                        top = (found, state)
            P.restore(start)
            if top is None:
                break
            (best, stop, ends), state = top
            P.restore(state)
            path += ends
        h /= 2
    return {"value": best, "pose": P.last(), "stop": stop, "path": path}


def follow(space, P, path, **walk):
    """Walk `path` (from P's pose, its first point) -> {reached, stop, pose}:
    the last point reached (its index) and what stopped the walk."""
    for i in range(1, len(path)):
        res = yield from space.walk(P, path[i], **walk)
        if res["stop"] or res["u"] < 1:
            return {"reached": i - 1, "stop": res["stop"], "pose": P.last()}
    return {"reached": len(path) - 1, "stop": None, "pose": P.last()}
