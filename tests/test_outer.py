"""twin/outer.py: a few-faced polytope around a hull grown by a pad."""

import numpy as np
import pytest
from scipy.optimize import nnls
from scipy.spatial import ConvexHull

from twin.outer import _bounded, outer

WEDGE = np.array([[0, 0, 0], [40, 0, 0], [40, 3, 0], [0, 0, 6], [40, 0, 6], [40, 3, 6]], float)  # a 4.3° edge at x = 0


def _shapes():
    rng = np.random.default_rng(3)
    t = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    cyl = np.vstack([np.c_[15 * np.cos(t), 15 * np.sin(t), np.full_like(t, z)] for z in (-20, 20)])
    tri = np.array([[0, 0, 0], [40, 0, 0], [0, 25, 0], [0, 0, 6], [40, 0, 6], [0, 25, 6]], float)  # a prism
    blob = rng.normal(size=(300, 3)) * [30, 12, 5]
    return {"cylinder": cyl, "prism": tri, "wedge": WEDGE, "blob": blob}


def _distance(pts, v):
    """Distance from v to hull(pts), independently of outer: the nearest convex combination (NNLS, Σλ = 1 weighted in)."""
    big = 1e4
    a = np.vstack([pts.T, np.full(len(pts), big)])
    lam = nnls(a, np.r_[v, big], maxiter=50 * len(pts))[0]
    return np.linalg.norm(pts.T @ lam - v)


def _check(pts, pad, tol):
    v = outer(pts, pad, tol)
    rng = np.random.default_rng(0)
    dirs = rng.normal(size=(4000, 3))
    dirs = np.vstack([dirs / np.linalg.norm(dirs, axis=1)[:, None], ConvexHull(pts).equations[:, :3]])
    grow = (v @ dirs.T).max(axis=0) - (pts @ dirs.T).max(axis=0)  # its support past the bare hull's
    assert grow.min() >= pad - 1e-9  # outside the hull grown by pad, in every direction
    assert max(_distance(pts, x) for x in v) <= pad + tol + 1e-6  # every vertex (so all of it) within pad + tol
    return v


@pytest.mark.parametrize("name", ["cylinder", "prism", "wedge", "blob"])
@pytest.mark.parametrize("tol", [0.1, 0.5])
def test_it_contains_the_grown_hull_within_tol(name, tol):
    _check(_shapes()[name], 0.1, tol)


def test_small_odd_point_sets_stay_within_tol():
    rng = np.random.default_rng(7)
    for _ in range(30):
        pts = rng.normal(size=(rng.integers(5, 14), 3)) * rng.uniform(1, 30, 3)
        _check(pts, 0.1, 0.1)


def test_a_sharp_edge_is_bevelled():
    v = outer(WEDGE, 0.1, 0.1)
    assert v[:, 0].min() >= -0.2 - 1e-9  # a facet plane pushed out by 0.1 would put the edge at x = −1.6


def test_a_slab_of_normals_bounds_nothing():
    box = np.vstack([np.eye(3), -np.eye(3)])
    assert _bounded(box)
    assert not _bounded(np.delete(box, 2, axis=0))  # +z removed: open upward
    assert not _bounded(box[[0, 1, 3, 4]])  # all in the xy plane: a prism


def test_a_looser_tol_keeps_fewer_vertices():
    pts = _shapes()["cylinder"]
    assert len(outer(pts, 0.1, 0.5)) < len(outer(pts, 0.1, 0.05))
