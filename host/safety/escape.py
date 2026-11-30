"""The way out of a rest outside the motion space, when the straight line does
not leave what the platform rests on (host/safety/guard.py; the rule: host/safety/wayout.py).

A machine that fell (released, or powered up cold) rests on its stops and on
its own parts; the straight line from there to where it is sent may press
them harder (a leg on its R1 stop, felix's deploy after a restart: the line
home held L1's crank yoke on its rod past SEPARATE samples). The way out is
then a descent: from the rest, each deficit (host/safety/wayout.py `deficits`: mm
short of the margin per pair, deg past a joint's range) is differentiated
along the six pose axes (central differences of the nominal report, H apart),
and the platform steps along the direction that shrinks the worst of them
fastest (a linear program over the sample box: no coordinate more than
WAY_STEP per sample), slightly toward the target among equals; every sample
is fed to the same rule as the straight line's, the direction taken anew
every CHUNK samples, until a sample is in the space with the error ball (then
the rest is a move: host/safety/guard.py). The waypoints (each chunk's end) are
what the host drives through (host/plan.py plan_path), at rest at each.
Refused when no direction shrinks every deficit (a local minimum: the reason
names the deficits that bind), when the rule refuses a sample, or past
MAX_SAMPLES.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
from scipy.optimize import linprog

from space.space import FAST

from .wayout import WAY_STEP, Exit, deficits, part

H = (0.05, 0.5)  # mm, deg: the central difference's half step; the wider one for a pair that reads flat
CHUNK = 4  # samples along one direction before it is taken anew
MAX_SAMPLES = 400  # 60 mm / deg of descent at most
TOWARD = 1e-3  # the target's weight among directions that shrink the deficits equally


def _what(k: tuple) -> str:
    return f"{part(k[1])} × {part(k[2])}" if k[0] == "pair" else f"L{k[1]} {k[2]}"


def direction(mover, x, now: dict, margin: float, target, held=(), seen=None) -> tuple[np.ndarray, float]:
    """(u, rate): the step (a sample's: |u_k| <= WAY_STEP) along which the worst of what it
    rests on falls fastest (the `held` pairs and the joints past their range, those whose
    gradient reads: a deep pair's depth is a flat lower bound, space/depth.py, but the joint
    whose stop it is reads exactly), none of the other deficits growing, and that rate
    (deficit units per sample; >= 0: none falls). Nothing held: the worst deficit. `seen`
    (key -> gradient row, updated): a pair that came off drops out of the report (it lists
    only some pairs past contact, measured: L3's motor block × rod at −0.0008 mm, then
    gone), so its last gradient is kept and the step may not go back along it."""
    step = np.array([WAY_STEP[0]] * 3 + [WAY_STEP[1]] * 3)
    sides = {h: _sides(mover, x, margin, h) for h in H[:1]}
    # every deficit now, and those about to be (a pair entering the margin within H): none may grow
    keys = sorted(set(now).union(*(set(a) | set(b) for a, b in filter(None, sides[H[0]]))), key=str)
    G = _gradient(sides[H[0]], keys, H[0])
    reads = np.abs(G * step).sum(1) > 1e-4  # deficit units per sample at most: else a flat bound
    if not reads.all():  # touching pairs whose depth reads 0 both sides (faces crossing): wider, one side off
        wide = _gradient(_sides(mover, x, margin, H[1]), keys, H[1])
        G[~reads] = wide[~reads]
        reads = np.abs(G * step).sum(1) > 1e-4
    if seen is not None:
        seen.update({key: G[i].copy() for i, key in enumerate(keys) if reads[i]})
        gone = [key for key in seen if key not in keys]  # off now: may not go back along its gradient
        if gone:
            keys, G, reads = keys + gone, np.vstack([G, [seen[k] for k in gone]]), np.r_[reads, [True] * len(gone)]
    rests = [key in now and reads[i] and (key[0] == "joint" or (key[1], key[2]) in held) for i, key in enumerate(keys)]
    if not any(rests):  # off what it rests on: toward the space, every deficit falling
        rests = [key in now and reads[i] for i, key in enumerate(keys)]
    toward = np.asarray(target, float) - x
    toward = toward / max(np.abs(toward / step).max(), 1e-12) / step  # unit in sample units
    # variables [v (6, in sample units: u = v·step), t]; min t − TOWARD·toward·v, s.t. |v| <= 1 and
    # (G·step)·v <= t for the deficits now (they must fall), <= 0 for those only about to be (none may grow)
    A = np.hstack([G * step, -np.array([[float(r)] for r in rests])])
    c = np.r_[-TOWARD * toward, 1.0]
    res = linprog(c, A_ub=A, b_ub=np.zeros(len(keys)), bounds=[(-1, 1)] * 6 + [(None, None)], method="highs")
    if not res.success:
        return np.zeros(6), 0.0
    return res.x[:6] * step, float(res.x[6])


def _sides(mover, x, margin: float, h: float) -> list:
    """Per axis (deficits at x + h e_k, at x − h e_k), None where a side leaves the legs' reach."""
    out = []
    for k in range(6):
        e = np.zeros(6)
        e[k] = h
        plus, minus = (mover.report(x + s * e) for s in (1, -1))
        out.append(None if "reach" in plus or "reach" in minus else (deficits(plus, margin), deficits(minus, margin)))
    return out


def _gradient(sides: list, keys: list, h: float) -> np.ndarray:
    G = np.zeros((len(keys), 6))
    for k, ab in enumerate(sides):
        if ab is not None:
            for i, key in enumerate(keys):  # a deficit gone on one side reads 0 there (the margin's edge)
                G[i, k] = (ab[0].get(key, 0.0) - ab[1].get(key, 0.0)) / (2 * h)
    return G


def descend(mover, start, target, margin: float, cancelled, progress=lambda stage, f: None):
    """(waypoints [start, …, w], c): down the deficits while it
    rests on something (a pair held, a joint past its range), then straight toward the target,
    every sample fed to one rule, until a sample c (on the line from w) is in the space with
    the error ball (from there on the caller's: host/safety/guard.py routes it). ValueError:
    refused (why), or cancelled. `progress(stage, fraction)`: down, how much of the worst
    deficit at the rest is gone; then the line's share walked."""
    m, rule = mover, Exit(margin)
    x = np.asarray(start, float).copy()
    m.reset()
    rep = m.report(x)
    if "reach" in rep:
        raise ValueError(f"the rest is out of the legs' reach (leg {rep['reach']})")
    if why := rule.feed(rep):
        raise ValueError(f"the rest itself: {why}")
    points, n, seen = [x.copy()], 0, {}
    worst0 = max(deficits(rep, margin).values(), default=0.0)

    def sample(y):
        nonlocal rep, n
        if cancelled():
            raise ValueError(f"the way out was cancelled after {n} samples")
        rep, n = m.report(y), n + 1
        if "reach" in rep:
            raise ValueError(f"the way out leaves the legs' reach (leg {rep['reach']}) after {n} samples")
        if why := rule.feed(rep):
            raise ValueError(f"the way out found does not leave what it rests on: {why} after {n} samples")
        return rule.clear and m.check(y, FAST) is None  # in the space (the fast wall's: safety.outside), the error ball too

    while rule.held or rep["joints"]:  # off what it rests on first
        if n >= MAX_SAMPLES:
            raise ValueError(f"still resting on something after {MAX_SAMPLES} samples")
        now = deficits(rep, margin)
        progress("down what it rests on", 1 - max(now.values(), default=0.0) / worst0 if worst0 > 0 else 1.0)
        u, rate = direction(m, x, now, margin, target, rule.held, seen)
        if rate >= 0:
            worst = sorted(now, key=lambda k: now[k], reverse=True)[:3]
            raise ValueError("no direction leaves what it rests on (" + ", ".join(
                f"{_what(k)} {now[k]:.3f}" for k in worst) + f") after {n} samples")
        for _ in range(CHUNK):
            x = x + u
            if sample(x):
                return points + [x.copy()], x.copy()
            if not (rule.held or rep["joints"]) or set(deficits(rep, margin)) - set(now):
                break  # off it, or a pair entered the margin: the direction anew (or straight on)
        points.append(x.copy())
    d = np.asarray(target, float) - x  # then straight toward the target, as a way out from a rest does
    k = max(1, math.ceil(max(np.abs(d[:3]).max() / WAY_STEP[0], np.abs(d[3:]).max() / WAY_STEP[1])))
    for i in range(1, k + 1):
        progress("toward the space", i / k)
        if sample(x + d * i / k):
            return points, x + d * i / k
    raise ValueError("the way out never enters the motion space")


GROUPS = ((2,), (0, 1), (3, 4, 5))  # z, then the plane, then the angles: one group at a time
PIECES = 4  # each segment walked in as many (its progress heard; the same walk: 1.28 vs 1.30 s on felix)


def route(mover, a, b, progress=lambda stage, f: None, via=None, cancelled=lambda: False) -> list[np.ndarray]:
    """Certified waypoints after `a` (in the space) to `b`: the straight line, else one coordinate
    group at a time (GROUPS, every order: the space is not convex, a collapse's way out came in
    beside L5's motor block and the line home from there grazed it), else through `via` (home:
    from just off the cold stops, a yawed low target is only reached from above), each segment
    walked on the meshes as any move. ValueError (the straight line's stop) if none is."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    try:
        return _route(mover, a, b, progress, cancelled)
    except ValueError:
        if via is None or np.allclose(via, a) or np.allclose(via, b) or cancelled():
            raise
        return [*_route(mover, a, via, progress, cancelled), *_route(mover, via, b, progress, cancelled)]


def _route(mover, a, b, progress, cancelled) -> list[np.ndarray]:
    first, orders = None, [None, *itertools.permutations(GROUPS)]
    for i, order in enumerate(orders):
        stage = "in the space, to the target" + (f" (one axis group at a time: order {i} of {len(orders) - 1})" if i else "")
        if order is None:
            seq = [b]
        else:
            x, seq = a.copy(), []
            for g in order:
                if not np.allclose(x[list(g)], b[list(g)]):
                    x = x.copy()
                    x[list(g)] = b[list(g)]
                    seq.append(x)
        mover.reset()
        if mover.check(a) is not None:
            raise ValueError("the way out's end left the motion space")
        if (stop := _walk(mover, a, seq, lambda f, s=stage: progress(s, f), cancelled)) is None:
            return seq
        first = first or stop
    raise ValueError(f"the way out leaves the motion space again ({first}), by any order of its axes")


def _walk(mover, a, seq, progress, cancelled) -> str | None:
    """The polyline a → seq on the meshes, PIECES a segment; its first stop's text, or None."""
    n, x = len(seq) * PIECES, a
    for j, w in enumerate(seq):
        for k in range(1, PIECES + 1):
            if cancelled():
                raise ValueError("the way out was cancelled while it was routed")
            progress((j * PIECES + k - 1) / n)
            walk = mover.segment(x + (w - x) * k / PIECES, meshes=True)
            if walk.stop is not None:
                return walk.stop["text"]
        x = w
    return None
