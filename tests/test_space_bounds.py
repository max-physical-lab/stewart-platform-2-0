"""The error ball's first-order bounds hold over the whole ball, not just at
the twelve extremes: where the lowest point changes (space/nbgeom.py
lowest), where the nearest features change (space/nbtree.py least), and
where a leg leaves its reach between the extremes (space/error.py slack)."""

from __future__ import annotations

import math

import coal
import numpy as np
import pytest

from space import nbtree
from space.nbtri import tri_tri
from space.error import ERR, extremes, slack
from space.nbgeom import lowest
from space.oracle import ball, fib
from space.platform import Platform
from space.scene import load_scene


def _linear_states(e, A, b):
    """13 states of x ↦ (I + Σ δ_a A_a) x + Σ δ_a b_a at δ = 0, then ±e along each of six axes."""
    R, t = [np.eye(3)], [np.zeros(3)]
    for s in (1, -1):
        for a in range(6):
            R.append(np.eye(3) + s * e * A[a]), t.append(s * e * b[a])
    return np.ascontiguousarray(R), np.ascontiguousarray(t)


def test_the_lowest_point_bound_holds_where_the_lowest_point_changes():
    """Two points: one still at height 0, one at 1 falling by δx + δy (each
    at most 1). At every extreme the least height stays 0, so a closure read
    from the least height at the extremes says it cannot fall; at the
    diagonal it falls to 1 − √2. Each point's own fall gives exactly that."""
    A = [np.zeros((3, 3)) for _ in range(6)]
    A[0][2, 2] = A[1][2, 2] = -1.0  # the height of (0, 0, 1) falls with δx and with δy
    R, t = _linear_states(1.0, A, [np.zeros(3)] * 6)
    V = np.array([[0.0, 0, 0], [0, 0, 1]])
    here, low = lowest(V, 0, 2, np.array([0.0, 0, 1]), R, t)
    heights = np.einsum("j,sjk,nk->sn", [0, 0, 1.0], R, V).min(1)  # the least height per state
    f = np.maximum(np.abs(heights[1:7] - heights[0]), np.abs(heights[7:] - heights[0]))
    assert here == 0 and (heights == 0).all() and max(np.linalg.norm(f[:3]), np.linalg.norm(f[3:])) == 0
    d = np.array([1, 1, 0]) / math.sqrt(2)  # the diagonal of the translation half
    true = min(0.0, 1 - d[0] - d[1])
    assert low == pytest.approx(1 - math.sqrt(2)) and low <= true + 1e-12


def _box(lo, hi):
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    V = np.array([[(hi if i & m else lo)[a] for a, m in enumerate((1, 2, 4))] for i in range(8)])
    F = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7),
         (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return V, np.array(F)


def _merge(*meshes):
    V, F, n = [], [], 0
    for v, f in meshes:
        V.append(v), F.append(f + n)
        n += len(v)
    return np.vstack(V), np.vstack(F)


def _bvh(V, F):
    m = coal.BVHModelOBBRSS()
    m.beginModel(len(F), len(V))
    m.addVertices(V)
    m.addTriangles(F)
    m.endModel()
    return m


def _rot(w, a):
    w = np.asarray(w, float) / np.linalg.norm(w)
    K = np.array([[0, -w[2], w[1]], [w[2], 0, -w[0]], [-w[1], w[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


# A U (part i, its hull swallowing k) and a block in its slot, 2 mm off each side
U = _merge(_box([0, 0, 0], [30, 10, 4]), _box([0, 0, 4], [4, 10, 20]), _box([26, 0, 4], [30, 10, 20]))
BLOCK = _box([6, 2, 8], [24, 8, 30])
C = np.array([15.0, 5, 19])  # the block's rotation center


def _ball_distance(e, rho, n=60):
    """The exact distance U × block at samples of the ball (translation |Δ| + ρθ ≤ e about C)."""
    a, b = _bvh(*U), _bvh(*BLOCK)
    rng, out = np.random.default_rng(0), []
    moves = [(e * u, None, 0.0) for u in fib(n)] + [(np.zeros(3), w, e / rho) for w in fib(n)]
    for _ in range(n):
        lam, u = rng.uniform(), rng.normal(size=3)
        moves.append((lam * e * u / np.linalg.norm(u), rng.normal(size=3), (1 - lam) * e / rho))
    for dc, w, th in moves:
        S = _rot(w, th) if th else np.eye(3)
        req, res = coal.DistanceRequest(), coal.DistanceResult()
        coal.distance(a, coal.Transform3s(), b, coal.Transform3s(S, C - S @ C + dc), req, res)
        out.append(res.min_distance)
    return min(out)


def test_two_triangles_closest_points_are_coals():
    """nbtri.tri_tri: the direction between two triangles' closest points; the
    slab along it is their distance where apart (coal), ≤ 0 where they cross."""
    rng = np.random.default_rng(3)
    for _ in range(2000):
        A, B = rng.normal(size=(3, 3)) * 3, rng.normal(size=(3, 3)) * 3 + rng.normal(size=3) * 4
        n = np.empty(3)
        ok = tri_tri(A, B, n)
        res = coal.DistanceResult()
        coal.distance(_bvh(A, np.array([[0, 1, 2]])), coal.Transform3s(), _bvh(B, np.array([[0, 1, 2]])),
                      coal.Transform3s(), coal.DistanceRequest(), res)
        if not ok:
            assert res.min_distance <= 1e-9
            continue
        gap = (A @ n).min() - (B @ n).max()
        assert gap <= max(res.min_distance, 0) + 1e-9
        if res.min_distance > 1e-6:
            assert gap == pytest.approx(res.min_distance, abs=1e-9)


def _least(e, rho, base):
    R, t = [np.eye(3)], [np.zeros(3)]
    for s in (1, -1):
        for a in range(3):
            R.append(np.eye(3)), t.append(s * e * np.eye(3)[a])
        for a in range(3):
            S = _rot(np.eye(3)[a], s * e / rho)
            R.append(S), t.append(C - S @ C)
    T = nbtree.pack([nbtree.build(*U), nbtree.build(*BLOCK)])
    return nbtree.least(*T[:7], T[7][1], T[7][0], np.ascontiguousarray(R), np.ascontiguousarray(t), base, False)


@pytest.mark.parametrize("e", [0.3, 0.8, 1.5])
def test_the_trees_bound_the_distance_over_the_ball_where_the_hulls_cannot(e):
    """The block sits inside the U's hull (no slab between the hulls), 2 mm
    from each arm: the trees' bound stays under the distance anywhere in the
    ball, and is short of 1.5 exactly where the ball brings them closer."""
    rho = 20.0  # turns large enough to matter on a 22 mm block
    low, true = _least(e, rho, 1.5), _ball_distance(e, rho)
    if low == math.inf:  # every node pair clears 1.5: certified
        assert true >= 1.5
    else:  # first order: the second-order rest is ~r·θ²/2
        assert low <= true + 1e-3 and low == pytest.approx(2 - e) and true < 1.5


def test_a_leg_leaving_its_reach_between_the_extremes_stops_the_slack():
    """Toward −x a leg runs out of reach. At the last pose whose twelve
    extremes all solve, the ball's own boundary does not (its steepest way
    out is between the axes), and slack stops there; along the way, slack
    passes only where the ball solves."""
    P = Platform(load_scene().rig)
    ext_ok = lambda: all(r.ok for r in P.solve_many(extremes(P.last(), P.center, ERR)))  # noqa: E731
    ball_ok = lambda: all(r.ok for r in P.solve_many(ball(P.last(), P.center, ERR, 200)[0]))  # noqa: E731
    x = 0.0
    while P.solve([x - 1, 0, 0, 0, 0, 0]).ok and ext_ok():
        x -= 1
        assert ball_ok() or "stop" in slack(P, ERR), f"x {x}: the ball leaves the IK, slack passes"
    lo, hi, s0 = x, x - 1, P.save()  # extremes solve at lo, not at hi (or hi leaves the IK)
    while lo - hi > 1e-3:
        mid = (lo + hi) / 2
        P.restore(s0)
        if P.solve([mid, 0, 0, 0, 0, 0]).ok and ext_ok():
            lo, s0 = mid, P.save()
        else:
            hi = mid
    P.restore(s0)
    assert ext_ok() and not ball_ok(), f"x {lo:.3f}: the extremes' edge, where the ball should not solve"
    assert slack(P, ERR)["stop"]["type"] == "reach"
