"""nbgeom.lowest's skip (nbfall.fall_cap) changes nothing: the same two
values bit for bit as every point's fall taken, on hull-like point clouds
carried by ball-like states, at ratios from 0 to past 1; and the cap is a
cap (no point's fall exceeds it)."""

import math

import numpy as np
from numba import njit

from space.nbfall import FORM, NS, W, fall, fall_cap
from space.nbgeom import PRUNE, _mtv, lowest


@njit()
def _every_point(V, lo, hi, axis, R, t, rr):  # nbgeom.lowest before the skip (4c619b8)
    m, tau, x, g, h = np.empty((NS, 3)), np.empty(NS), np.empty(NS), np.empty(6), np.empty(6)
    for s in range(NS):
        _mtv(R[s], axis, m[s])
        tau[s] = axis[0] * t[s, 0] + axis[1] * t[s, 1] + axis[2] * t[s, 2]
    here, low = math.inf, math.inf
    for j in range(lo, hi):
        for s in range(NS):
            x[s] = V[j, 0] * m[s, 0] + V[j, 1] * m[s, 1] + V[j, 2] * m[s, 2] + tau[s]
        a, b = fall(x, g, h, rr, FORM)
        here = min(here, x[0])
        low = min(low, x[0] - a - b)
    return here, low


def _rot(v):
    a = np.linalg.norm(v)
    if a == 0:
        return np.eye(3)
    k = v / a
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


def _states(rng, e, rho):
    """NS placements of a ball-like set: a base placement moved by each state's
    place in the ball (nbfall.W: translations in e, turns in e/ρ), plus noise
    standing for the curvature."""
    R0, t0 = _rot(rng.normal(size=3)), rng.normal(size=3) * 50
    R, t = np.empty((NS, 3, 3)), np.empty((NS, 3))
    for s in range(NS):
        w = W[s] * (1 + 0.05 * rng.normal(size=6)) if s else W[s]
        R[s] = _rot(w[3:] * e / rho) @ R0
        t[s] = t0 + w[:3] * e
    return R, t


def test_the_skip_changes_nothing_and_the_cap_caps():
    rng = np.random.default_rng(3)
    skipped = 0
    for n in range(400):
        V = rng.normal(size=(int(rng.integers(1, 400)), 3)) * rng.uniform(1, 80, 3) + rng.normal(size=3) * 30
        axis = rng.normal(size=3)
        axis /= np.linalg.norm(axis)
        R, t = _states(rng, rng.choice([0.0, 0.5, 1.5, 5.0]), 150.0)
        rr = float(rng.choice([0.0, 0.01, 0.2, 0.6, 0.99, 1.0, 3.0]))
        lo, hi = sorted(rng.integers(0, len(V) + 1, 2))
        want = _every_point(V, lo, hi, axis, R, t, rr)
        got = lowest(V, lo, hi, axis, R, t, rr)
        assert got == want or (np.isnan(want[1]) and np.isnan(got[1]) and got[0] == want[0]), (n, got, want)
        if hi - lo >= PRUNE and rr < 1:
            m = np.stack([R[s].T @ axis for s in range(NS)])
            tau = t @ axis
            box = V[lo:hi].min(0), V[lo:hi].max(0)
            c, rad = (box[0] + box[1]) / 2, np.linalg.norm(box[1] - box[0]) / 2
            cap = fall_cap(m, tau, c, rad, rr, np.empty(NS), np.empty(27), np.empty(27), np.empty(5), np.empty(5))
            g, h = np.empty(6), np.empty(6)
            falls = [sum(fall(V[j] @ m.T + tau, g, h, rr, FORM)) for j in range(lo, hi)]
            assert max(falls) <= cap * (1 + 1e-12), (n, max(falls), cap)
            skipped += sum(V[j] @ m[0] + tau[0] - cap >= want[1] for j in range(lo, hi))
    assert skipped > 1000  # the skip is exercised


def test_the_skip_holds_where_the_falls_are_rounding_amplified():
    """A part turning about the query axis (its slopes and curvature only
    rounding), coplanar lowest points, ratios up to just under 1 (where rest()
    amplifies the rounding ~r/(1 − r)): still the same bits (review of
    3502d33: the fixed 1e-9 margin let 422 of 1500 differ at r = 0.9999)."""
    rng = np.random.default_rng(1)
    for _ in range(300):
        A = rng.normal(size=3)
        A /= np.linalg.norm(A)
        th = W[:, 3] * 0.01 * (1 + 0.05 * rng.normal(size=NS))
        th[0] = 0
        R0 = _rot(A * rng.uniform(0, 3))
        R = np.stack([_rot(A * th[s]) @ R0 for s in range(NS)])
        t = np.tile(rng.normal(size=3) * 80, (NS, 1))
        a0 = R0.T @ A
        u = np.cross(a0, [1, 0, 0])
        u /= np.linalg.norm(u)
        v = np.cross(a0, u)
        P = rng.normal(size=(60, 1)) * 40 * u + rng.normal(size=(60, 1)) * 40 * v + 120 * a0
        V = np.ascontiguousarray(np.vstack([P, rng.uniform(0, 30, (30, 1)) * a0 + P[:30]]))
        for rr in (0.0, 0.9, 0.999, 0.9999, 0.99999, 0.999999):
            assert lowest(V, 0, len(V), A, R, t, rr) == _every_point(V, 0, len(V), A, R, t, rr), rr
