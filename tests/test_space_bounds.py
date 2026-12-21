"""The error ball's bounds hold over the whole ball, not just at its states:
where the lowest point changes (space/nbgeom.py lowest), where the nearest
features change (space/nbtree.py least), where a leg leaves its reach
between the extremes (space/error.py slack), and where a quantity curves
between the axes (space/nbfall.py fall: the mixes)."""

from __future__ import annotations

import math

import coal
import numpy as np
import pytest

from space import nbfall, nbtree
from space.nbtri import tri_tri
from space.error import ERR, extremes, slack, states
from core.angle import wrap
from space.nbgeom import lowest
from space.oracle import ball, fib
from space.tracked_platform import Platform
from space.scene import load_scene
from core.rot import rot, rotvec
from space.coal_oracle import bvh


def _linear_states(e, A, b):
    """The ball's states (space/nbfall.py W) of x ↦ (I + Σ δ_a A_a) x + Σ δ_a b_a, δ = e·w."""
    R = [np.eye(3) + sum(e * w[a] * A[a] for a in range(6)) for w in nbfall.W]
    t = [sum(e * w[a] * b[a] for a in range(6)) for w in nbfall.W]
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
    here, low = lowest(V, 0, 2, np.array([0.0, 0, 1]), R, t, 0.0)
    heights = np.einsum("j,sjk,nk->sn", [0, 0, 1.0], R, V).min(1)  # the least height per state
    f = np.maximum(np.abs(heights[1:7] - heights[0]), np.abs(heights[7:13] - heights[0]))
    assert here == 0 and (heights[:13] == 0).all() and max(np.linalg.norm(f[:3]), np.linalg.norm(f[3:])) == 0
    d = np.array([1, 1, 0]) / math.sqrt(2)  # the diagonal of the translation half
    true = min(0.0, 1 - d[0] - d[1])
    assert low == pytest.approx(1 - math.sqrt(2)) and low <= true + 1e-12


def _box(lo, hi):
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    V = np.array([[(hi if i & m else lo)[a] for a, m in enumerate((1, 2, 4))] for i in range(8)])
    F = [
        (0, 2, 1),
        (1, 2, 3),
        (4, 5, 6),
        (5, 7, 6),
        (0, 1, 4),
        (1, 5, 4),
        (2, 6, 3),
        (3, 6, 7),
        (0, 4, 2),
        (2, 4, 6),
        (1, 3, 5),
        (3, 7, 5),
    ]
    return V, np.array(F)


def _merge(*meshes):
    V, F, n = [], [], 0
    for v, f in meshes:
        V.append(v)
        F.append(f + n)
        n += len(v)
    return np.vstack(V), np.vstack(F)


# A U (part i, its hull swallowing k) and a block in its slot, 2 mm off each side
U = _merge(_box([0, 0, 0], [30, 10, 4]), _box([0, 0, 4], [4, 10, 20]), _box([26, 0, 4], [30, 10, 20]))
BLOCK = _box([6, 2, 8], [24, 8, 30])
C = np.array([15.0, 5, 19])  # the block's rotation center


def _ball_distance(e, rho, n=60):
    """The exact distance U × block at samples of the ball (translation |Δ| + ρθ ≤ e about C)."""
    a, b = bvh(*U), bvh(*BLOCK)
    rng, out = np.random.default_rng(0), []
    moves: list[tuple[np.ndarray, np.ndarray | None, float]] = [(e * u, None, 0.0) for u in fib(n)]
    moves += [(np.zeros(3), w, e / rho) for w in fib(n)]
    for _ in range(n):
        lam, u = rng.uniform(), rng.normal(size=3)
        moves.append((lam * e * u / np.linalg.norm(u), rng.normal(size=3), (1 - lam) * e / rho))
    for dc, w, th in moves:
        S = rot((w := np.asarray(w, float)) / np.linalg.norm(w), th) if th else np.eye(3)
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
        coal.distance(
            bvh(A, np.array([[0, 1, 2]])),
            coal.Transform3s(),
            bvh(B, np.array([[0, 1, 2]])),
            coal.Transform3s(),
            coal.DistanceRequest(),
            res,
        )
        if not ok:
            assert res.min_distance <= 1e-9
            continue
        gap = (A @ n).min() - (B @ n).max()
        assert gap <= max(res.min_distance, 0) + 1e-9
        if res.min_distance > 1e-6:
            assert gap == pytest.approx(res.min_distance, abs=1e-9)


def _least(e, rho, base, need=False):
    R, t = [], []
    for w in nbfall.W:  # each state: e·w[:3] of translation, the turn e/ρ·w[3:] about C
        om = e / rho * w[3:]
        S = rotvec(om)
        R.append(S)
        t.append(C - S @ C + e * w[:3])
    T = nbtree.pack([nbtree.build(*U), nbtree.build(*BLOCK)])
    if need:  # the full walk started from the early one's bound (a probe's need)
        return nbtree.need(
            *T[:7], T[7][1], T[7][0], np.ascontiguousarray(R), np.ascontiguousarray(t), base, 0.0, len(T[1]) - T[7][1]
        )
    return nbtree.least(
        *T[:7],
        T[7][1],
        T[7][0],
        np.ascontiguousarray(R),
        np.ascontiguousarray(t),
        base,
        False,
        0.0,
        len(T[1]) - T[7][1],
        np.empty(2, np.int64),
    )


@pytest.mark.parametrize("e", [0.3, 0.8, 1.5])
def test_the_trees_bound_the_distance_over_the_ball_where_the_hulls_cannot(e):
    """The block sits inside the U's hull (no slab between the hulls), 2 mm
    from each arm: the trees' bound stays under the distance anywhere in the
    ball, and is short of 1.5 exactly where the ball brings them closer."""
    rho = 20.0  # turns large enough to matter on a 22 mm block
    true = _ball_distance(e, rho)
    for low in (_least(e, rho, 1.5), _least(e, rho, 1.5, need=True)):
        if low == math.inf:  # every node pair clears 1.5: certified
            assert true >= 1.5
        else:  # the slide e, less the turn's curvature share (the block's arc off its tangent, ~r·θ²/2)
            assert low <= true < 1.5 and 2 - e - 0.1 < low < 2 - e


def _ball_w(n, seed=0):
    """Points of the unit ball {|u| + |v| ≤ 1} (units of e and e/ρ), its boundary mostly."""
    rng = np.random.default_rng(seed)
    lam, u, v = rng.uniform(size=n), rng.normal(size=(n, 3)), rng.normal(size=(n, 3))
    s = rng.uniform(size=n) ** 0.1
    return np.hstack(
        [
            (s * lam)[:, None] * u / np.linalg.norm(u, axis=1, keepdims=True),
            (s * (1 - lam))[:, None] * v / np.linalg.norm(v, axis=1, keepdims=True),
        ]
    )


def test_the_fall_holds_where_a_quantity_curves_between_the_axes():
    """f = w_x·w_y + w_y·w_roll is 0 at every extreme (a first-order bound
    from them says it cannot change) but reaches 1/2 between the axes; the
    mixes give its whole curvature, so fall bounds any quadratic over the
    ball, within ~2×; past it (rest) grows with the source's ratio,
    infinite from 1."""
    W, S = nbfall.W, _ball_w(20000)
    f = lambda w: w[..., 0] * w[..., 1] + w[..., 1] * w[..., 3]
    out = np.empty(1)
    assert np.abs(f(W[1:13])).max() == 0 and np.abs(f(S)).max() > 0.45
    nbfall.falls(np.ascontiguousarray(f(W)[:, None]), np.zeros(1), nbfall.FORM, out)
    assert np.abs(f(S)).max() <= out[0]
    rng, tight = np.random.default_rng(1), []
    for _ in range(100):
        g, H = rng.normal(size=6), rng.normal(size=(6, 6))
        q = lambda w, g=g, H=H: w @ g + 0.5 * np.einsum("...i,ij,...j->...", w, H + H.T, w)
        nbfall.falls(np.ascontiguousarray(q(W)[:, None]), np.zeros(1), nbfall.FORM, out)
        tight.append(np.abs(q(S)).max() / out[0])
    assert max(tight) <= 1 and min(tight) > 0.4  # Frobenius norms of the blocks: within ~2×
    x = q(W)[:, None]
    for r, more in ((0.3, True), (0.6, True), (1.0, None)):
        last = out[0]
        nbfall.falls(np.ascontiguousarray(x), np.array([r]), nbfall.FORM, out)
        assert out[0] == math.inf if more is None else out[0] > last


def test_the_joints_swing_over_the_ball_is_bounded_past_first_order():
    """A pose where the joints swing ~5° within the error: R1's swing,
    sampled on the ball, exceeds what its twelve extremes give to first
    order; the slack (second order and past) bounds every joint's."""
    P = Platform(load_scene().rig)
    # measured regression value (regime locator): at ~1.44x R1 swings past first order (1.0x: under it; from ~1.47x the slack has no bound)
    q = np.array([-23.961, -38.206, 23.976, -2.743, -16.245, -17.796]) * 1.44
    assert all(P.solve(u * q).ok for u in np.linspace(0, 1, 200)[1:])
    s, q0 = slack(P, ERR), P.last_q()
    d = np.abs(wrap(np.stack([r.q for r in P.solve_many(extremes(P.last(), P.center, ERR))]) - q0))
    d = np.maximum(d[:6], d[6:])
    first = np.maximum(np.sqrt((d[:3] ** 2).sum(0)), np.sqrt((d[3:] ** 2).sum(0)))
    sampled = np.abs(wrap(np.stack([r.q for r in P.solve_many(ball(P.last(), P.center, ERR, 400)[0])]) - q0)).max(0)
    assert (sampled[:, 2] - first[:, 2]).max() > math.radians(0.01)
    assert (sampled <= s["dq"]).all() and (s["ratio"] < 1).all()


def test_a_leg_leaving_its_reach_between_the_extremes_stops_the_slack():
    """Toward −x a leg runs out of reach. At the last pose whose twelve
    extremes all solve, the ball's own boundary does not (its steepest way
    out is between the axes), and slack stops there; along the way, slack
    passes only where the ball solves."""
    P = Platform(load_scene().rig)
    ext_ok = lambda: all(r.ok for r in P.solve_many(extremes(P.last(), P.center, ERR)))
    ball_ok = lambda: all(r.ok for r in P.solve_many(ball(P.last(), P.center, ERR, 200)[0]))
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
    assert all(r.ok for r in P.solve_many(states(P.last(), P.center, ERR)))  # so the stop is the residuals' fall
    assert slack(P, ERR)["stop"]["type"] == "reach"
