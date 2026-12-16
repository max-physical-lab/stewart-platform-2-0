"""space/nbobb.py (the boxes the exact mesh queries cut node pairs with): every box holds its node's triangles, and the gap of two boxes
never exceeds the distance of what they hold (a bound that cut a pair that is within would change a verdict)."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.spatial import ConvexHull

from space import nbmesh, nbobb, nbtree


def _blob(n: int, seed: int, long: float = 1.0):
    """A closed bumpy mesh stretched `long` times along x (long thin triangles: what a sphere bounds badly)."""
    r = np.random.default_rng(seed)
    p = r.normal(size=(n, 3))
    p = p / np.linalg.norm(p, axis=1, keepdims=True) * (10 + 0.5 * r.normal(size=(n, 1)))
    p[:, 0] *= long
    return p, ConvexHull(p).simplices.copy()


def _rot(seed: int):
    q, _ = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
    return q * np.sign(np.linalg.det(q))


@pytest.fixture(scope="module")
def trees():
    ts = [nbobb.of(nbtree.build(*_blob(300, 1, 4.0))), nbobb.of(nbtree.build(*_blob(400, 2, 0.3)))]
    return ts, nbtree.pack(ts), nbobb.pack(ts)


def test_a_box_holds_every_corner_of_its_node(trees):
    ts, T, B = trees
    bc, bA, bh = B
    P, lo, hi = T[0], T[1], T[2]
    assert len(bc) == len(lo)
    for n in np.random.default_rng(3).choice(len(lo), 400, replace=False):
        local = (P[lo[n] : hi[n]] - bc[n]) @ bA[n].T  # the corners along the box's axes
        assert (np.abs(local) <= bh[n] + 1e-12).all()
        assert np.allclose(bA[n] @ bA[n].T, np.eye(3), atol=1e-12)


def test_packed_boxes_are_the_fit_of_the_packed_trees(trees):
    _, T, B = trees
    for got, want in zip(B, nbobb.fit(T[0], T[1], T[2]), strict=True):
        assert np.allclose(got, want, atol=1e-9)


@pytest.mark.parametrize("seed", range(6))
def test_the_gap_of_two_boxes_never_exceeds_the_distance_of_their_triangles(trees, seed):
    """For random node pairs at random placements: the gap (nbobb.gap) at most the least distance of any of their triangles (tri_dist)."""
    ts, T, B = trees
    bc, bA, bh = B
    P, lo, hi = T[0], T[1], T[2]
    r = np.random.default_rng(seed)
    R = _rot(seed)
    t = r.normal(size=3) * 18
    s, w, pa, pb = np.empty(15), np.empty(6), np.empty(3), np.empty(3)
    for _ in range(60):
        a, b = (
            int(r.integers(T[7][1], len(lo))),
            int(r.integers(0, T[7][1])),
        )  # a in tree 1 (carried by R, t), b in tree 0
        g = nbobb.gap(R, t, bc, bA, bh, a, b, np.inf, s)
        A = np.ascontiguousarray(P[lo[a] : hi[a]] @ R.T + t).reshape(-1, 3, 3)
        Bt = P[lo[b] : hi[b]].reshape(-1, 3, 3)
        least = min(nbmesh.tri_dist(np.ascontiguousarray(x), np.ascontiguousarray(y), pa, pb, w) for x in A for y in Bt)
        assert g <= least + 1e-9, (a, b, g, least)


def test_a_cut_pair_is_far_and_a_near_one_is_not(trees):
    ts, T, B = trees
    bc, bA, bh = B
    s = np.empty(15)
    root1, root0 = int(T[7][1]), int(T[7][0])
    far = nbobb.gap(np.eye(3), np.array([200.0, 0, 0]), bc, bA, bh, root1, root0, 5.0, s)
    near = nbobb.gap(np.eye(3), np.zeros(3), bc, bA, bh, root1, root0, 5.0, s)
    assert far > 5.0 and near <= 0.0
