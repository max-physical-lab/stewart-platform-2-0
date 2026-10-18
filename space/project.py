"""The one wall (host/safety.py): every input is projected onto the motion
space the fast mesh test certifies (space/probe.py fast: a pose it passes,
the mesh test passes), walked from where the platform is, never jumping a
wall.

walk(sp, P, to): the straight line from P's pose to `to`, sampled so the
error balls of consecutive samples overlap. A sample passes only if every
pose of its ball is feasible with the design clearance (IK on the branch,
every joint in its range, every pair at its base); a pose between two
passing samples, at most COVER·e apart in the ball's own measure
(|Δxyz| + ρ·Σ|Δangle|: the ball is the hull of translations ≤ e and turns
≤ e/ρ about the rotation center, and a turn of Euler angles turns by at
most the sum of their changes), lies in one of their balls, so it is
feasible too: nothing between samples to miss, no kinematic march first.
The first sample that fails is bisected to TOL.
project(sp, P, to): walk's result, run through.
ranges(sp, P, pose, box): per pose axis, the connected interval [lo, hi]
around pose with the other five fixed: the walks along the axis both ways,
each at most to the box's end (a slider's track: an end the walk reaches is
free, why None), coarse to fine (climb): a sample certified with a ball of
radius E covers every pose within E of it, so samples whose balls are E and
E' may lie (E + E')·(1 − 1e-9) apart — the same cover as walk's, with
fewer samples where the walls are far; the balls double while they pass and
halve where they fail, down to e, where walk's bisection finds the wall.
"""

from __future__ import annotations

import math

import numpy as np

COVER = 2 * (1 - 1e-9)  # consecutive samples at most this many e apart: their balls meet on the segment
LADDER = 2  # ranges: balls up to e·2^LADDER (climb; 2 asks fewest: a larger ball rarely passes, space.climbaudit)
SPAN = np.array([200, 200, 200, 90, 90, 90], float)  # mm, deg: an axis walk's target, past every wall


def ball_measure(d, rho: float) -> float:
    """How far a pose step d moves the platform in the error ball's measure (mm)."""
    d = np.asarray(d, float)
    return float(np.linalg.norm(d[:3]) + rho * np.abs(d[3:]).sum() * math.pi / 180)


def walk(sp, P, start, to, tol):
    """A generator (yields u after each sample) -> {pose, u, stop}: the last
    certified pose on the line from P's pose to `to` (space/space.py walk with
    meshes=FAST; tol: the boundary's resolution per axis)."""
    from .space import FAST
    if sp.err is None:
        raise ValueError("the fast wall walks the error ball's cover: a Space with err")
    to = np.asarray(to, float)
    if to.shape != (6,) or not np.isfinite(to).all():
        raise ValueError(f"walk to {to!r}: want 6 finite numbers")
    frm = P.last()
    d = to - frm
    at = lambda u: frm + u * d  # noqa: E731
    moving = np.abs(d) > 1e-12
    if not moving.any():
        return {"pose": frm, "u": 1.0, "stop": None}
    tol_u = float(np.min(tol[moving] / np.abs(d[moving])))
    h = min(1.0, COVER * sp.err["e"] / ball_measure(d, sp.err["rho"]))
    if not sp._known(P, FAST):
        c = sp.check(P, frm, FAST)
        if c["stop"]:
            return {"pose": frm, "u": 0.0, "stop": c["stop"]}
    u, s0 = 0.0, P.save()
    while u < 1:
        u1 = min(1.0, u + h)
        c = sp.check(P, at(u1), FAST)
        yield u1
        if c["stop"]:
            r = yield from _bisect(sp, P, at, u, u1, s0, c["stop"], tol_u)
            sp._mark(P, FAST)
            return r
        u, s0 = u1, P.save()
    return {"pose": at(1.0), "u": 1.0, "stop": None}


def _bisect(sp, P, at, a, b, s0, stop, tol_u):
    """The last sample that passes between a (passed, P's state s0) and b (failed: stop), to tol_u."""
    from .space import FAST
    while b - a > tol_u:
        mid = (a + b) / 2
        P.restore(s0)
        c = sp.check(P, at(mid), FAST)
        yield mid
        if c["stop"]:
            b, stop = mid, c["stop"]
        else:
            a, s0 = mid, P.save()
    P.restore(s0)
    return {"pose": at(a), "u": a, "stop": stop}


def ladder(sp) -> list:
    """sp and its twins at error balls e·2^j (j = 1 … LADDER): one collider, its tables and probe."""
    if getattr(sp, "_ladder", None) is None:
        from .space import Space
        e, rho = sp.err["e"], sp.err["rho"]
        sp._ladder = [sp] + [Space(sp.rig, sp.collider, sp.limits, sp.margin, sp.step, {"e": e * 2 ** j, "rho": rho})
                             for j in range(1, LADDER + 1)]
    return sp._ladder


def climb(sp, P, to, tol):
    """walk's result (P's pose certified with e already), coarse to fine: each
    sample's ball one level up from the last one's, down a level per failure
    (a level that failed is not tried again on this walk), then walk's
    bisection with e (a generator, as walk)."""
    from .space import FAST
    L, e, to, frm = ladder(sp), sp.err["e"], np.asarray(to, float), P.last()
    d = to - frm
    at = lambda u: frm + u * d  # noqa: E731
    moving = np.abs(d) > 1e-12
    if not moving.any():
        return {"pose": frm, "u": 1.0, "stop": None}
    tol_u, unit = float(np.min(tol[moving] / np.abs(d[moving]))), ball_measure(d, sp.err["rho"])
    u, j, top, s0 = 0.0, 0, LADDER, P.save()
    while u < 1:
        k = min(j + 1, top)
        while True:
            u1 = min(1.0, u + e * (2 ** j + 2 ** k) * (1 - 1e-9) / unit)
            c = L[k].check(P, at(u1), FAST)
            yield u1
            if not c["stop"] or k == 0:
                break
            top = k = k - 1
        if c["stop"]:
            return (yield from _bisect(sp, P, at, u, u1, s0, c["stop"], tol_u))
        u, j, s0 = u1, k, P.save()
    return {"pose": at(1.0), "u": 1.0, "stop": None}


def project(sp, P, to) -> dict:
    """The farthest certified pose on the line from P's pose to `to` -> {pose,
    u, stop} (P ends there): for the stream, scripts and an RL action's clamp."""
    from .space import FAST, run
    return run(sp.walk(P, np.asarray(to, float), meshes=FAST))


def ranges(sp, P, pose, box=None):
    """A generator (yields between samples) -> per axis the connected interval
    around `pose` the fast wall certifies (climb) with the other five fixed, within
    box ([lo, hi], 6 each: no walk past them; None: SPAN): {pose, lo, hi (6
    each), why: {lo, hi} (each axis's stop, text; None: free to the end)},
    or {refused} where `pose` itself is not on it. P is reset and ends at `pose`."""
    from .kinematic import stop_text
    from .space import FAST, TOL
    P.reset()
    c = sp.check(P, np.asarray(pose, float), FAST)
    if c["stop"]:
        return {"pose": list(map(float, pose)), "refused": stop_text(c["stop"])}
    x, s0 = P.last(), P.save()
    ends = (x - SPAN, x + SPAN) if box is None else (np.minimum(x, box[0]), np.maximum(x, box[1]))
    lo, hi, why = x.copy(), x.copy(), {"lo": [None] * 6, "hi": [None] * 6}
    for k in range(6):
        for end, out, key in ((ends[0], lo, "lo"), (ends[1], hi, "hi")):
            to = x.copy()
            to[k] = end[k]
            try:
                r = yield from climb(sp, P, to, TOL)
            finally:
                P.restore(s0)
            out[k] = r["pose"][k]
            why[key][k] = stop_text(r["stop"]) if r["stop"] else None
    return {"pose": x.tolist(), "lo": lo.tolist(), "hi": hi.tolist(), "why": why}
