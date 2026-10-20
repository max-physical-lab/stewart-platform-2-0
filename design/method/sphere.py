"""Adaptive worst-direction search (design/method/sphere.mjs, ported): the
direction of least reach s(d) on the unit sphere of normalized pose space,
by pattern search from seed rays (the worst of a level's fixed rays). s(d)
is the first stop along d — a minimum of smooth constraint roots, so
piecewise smooth: compass steps in the tangent space (no derivatives),
halved when no step improves.
  minimize(f, seeds, step, tol, budget) -> {s, dir, evals, from}
f(d) -> s for a unit 6-vector d.
"""

from __future__ import annotations

import math


def _unit(v):
    m = math.hypot(*v)
    return [x / m for x in v]


def _tangent(d):
    """Orthonormal basis of the tangent space at unit d (Gram–Schmidt on the axes)."""
    out = []
    for k in range(6):
        if len(out) >= 5:
            break
        v = [1.0 if i == k else 0.0 for i in range(6)]
        for b in [d, *out]:
            p = sum(x * b[i] for i, x in enumerate(v))
            v = [x - p * b[i] for i, x in enumerate(v)]
        m = math.hypot(*v)
        if m > 1e-6:
            out.append([x / m for x in v])
    return out


def minimize(f, seeds, step=0.2, tol=2e-3, budget=400) -> dict:
    evals = 0

    def F(d):
        nonlocal evals
        evals += 1
        return f(d)
    best: dict | None = None
    for seed in seeds:
        d = _unit(seed)
        s, h = F(d), step
        while h > tol and evals < budget:
            moved = False
            for t in _tangent(d):
                for sign in (1, -1):
                    c = _unit([x + sign * h * t[i] for i, x in enumerate(d)])
                    sc = F(c)
                    if sc < s - 1e-9:
                        d, s, moved = c, sc, True
                        break
                if moved:
                    break
            if not moved:
                h /= 2
        if best is None or s < best["s"]:
            best = {"s": s, "dir": d, "from": seed}
    assert best is not None
    return {**best, "evals": evals}
