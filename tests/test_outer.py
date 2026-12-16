"""twin/outer.py: a few-faced polytope around a hull grown by a pad."""

import numpy as np
import pytest
from scipy.optimize import nnls
from scipy.spatial import ConvexHull

from twin.outer import _bounded, closest, outer

WEDGE = np.array([[0, 0, 0], [40, 0, 0], [40, 3, 0], [0, 0, 6], [40, 0, 6], [40, 3, 6]], float)  # a 4.3° edge at x = 0


def _shapes():
    rng = np.random.default_rng(3)
    t = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    cyl = np.vstack([np.c_[15 * np.cos(t), 15 * np.sin(t), np.full_like(t, z)] for z in (-20, 20)])
    tri = np.array([[0, 0, 0], [40, 0, 0], [0, 25, 0], [0, 0, 6], [40, 0, 6], [0, 25, 6]], float)  # a prism
    blob = rng.normal(size=(300, 3)) * [30, 12, 5]
    return {"cylinder": cyl, "prism": tri, "wedge": WEDGE, "blob": blob}


def _distance(pts, v):
    """Distance from v to hull(pts), independently of outer: the nearest
    convex combination (NNLS, Σλ = 1 weighted in), on coordinates centred
    and scaled to 1 (the weighted row's error grows with their size)."""
    c, s = pts.mean(axis=0), np.ptp(pts, axis=0).max()
    big = 1e6
    a = np.vstack([((pts - c) / s).T, np.full(len(pts), big)])
    lam = nnls(a, np.r_[(v - c) / s, big], maxiter=50 * len(pts))[0]
    return np.linalg.norm(pts.T @ lam - v)


def _check(pts, pad, tol):
    v = outer(pts, pad, tol)
    faces = ConvexHull(v).equations  # n·x + e ≤ 0: P ⊇ hull ⊕ ball(pad) exactly when each face clears the hull by pad
    assert (-faces[:, 3] - (pts @ faces[:, :3].T).max(axis=0)).min() >= pad - 1e-9
    assert max(_distance(pts, x) for x in v) <= pad + tol + 1e-6  # every vertex (so all of it) within pad + tol
    return v


@pytest.mark.parametrize("name", ["cylinder", "prism", "wedge", "blob"])
@pytest.mark.parametrize("tol", [0.1, 0.5])
def test_it_contains_the_grown_hull_within_tol(name, tol):
    _check(_shapes()[name], 0.1, tol)
    _check(_shapes()[name] + [180.0, -240.0, 35.0], 0.1, tol)  # where CAD puts parts


def test_small_odd_point_sets_stay_within_tol():
    rng = np.random.default_rng(7)
    for _ in range(30):
        pts = rng.normal(size=(rng.integers(5, 14), 3)) * rng.uniform(1, 30, 3)
        _check(pts, 0.1, 0.1)


def test_a_sharp_edge_is_bevelled():
    v = outer(WEDGE, 0.1, 0.1)
    assert v[:, 0].min() >= -0.2 - 1e-9  # a facet plane pushed out by 0.1 would put the edge at x = −1.6


def test_the_closest_point_on_triangles_is_exact():
    rng = np.random.default_rng(2)
    tri = rng.normal(size=(30, 3, 3)) * 10
    tri[0] = [[0, 0, 0], [1, 0, 0], [2, 0, 0]]  # no area: its edges
    p = rng.normal(size=(50, 3)) * 20
    u = rng.random((30, 4000, 2))
    u[u.sum(-1) > 1] = 1 - u[u.sum(-1) > 1]
    a, b, c = (tri[:, k][:, None] for k in range(3))
    sample = (a + u[..., :1] * (b - a) + u[..., 1:] * (c - a)).reshape(-1, 3)
    sample = np.vstack(
        [sample, *(tri[:, k] + s * (tri[:, (k + 1) % 3] - tri[:, k]) for k in range(3) for s in np.linspace(0, 1, 200))]
    )
    brute = np.sqrt(((p[:, None] - sample[None]) ** 2).sum(-1).min(axis=1))
    exact = np.linalg.norm(closest(p, tri) - p, axis=1)
    assert (exact <= brute + 1e-9).all() and (
        brute - exact
    ).max() < 0.2  # never farther than a sample; samples ~0.1 apart
    assert np.isclose(np.linalg.norm(closest(np.array([[0.5, 5.0, 0.0]]), tri[:1]) - [0.5, 5.0, 0.0]), 5.0)


def test_searching_only_the_faces_a_point_sees_finds_the_same_point():
    rng = np.random.default_rng(4)
    pts = rng.normal(size=(200, 3)) * [30, 12, 5] + [180, -240, 35]
    h = ConvexHull(pts)
    tri = pts[h.simplices]
    p = np.vstack(
        [
            rng.normal(size=(300, 3)) * 40 + [180, -240, 35],  # outside and inside
            tri[:20].mean(axis=1),
        ]
    )  # on faces
    assert np.abs(closest(p, tri, h.equations) - closest(p, tri)).max() < 1e-9


def test_a_slab_of_normals_bounds_nothing():
    box = np.vstack([np.eye(3), -np.eye(3)])
    assert _bounded(box)
    assert not _bounded(np.delete(box, 2, axis=0))  # +z removed: open upward
    assert not _bounded(box[[0, 1, 3, 4]])  # all in the xy plane: a prism


def test_a_looser_tol_keeps_fewer_vertices():
    pts = _shapes()["cylinder"]
    assert len(outer(pts, 0.1, 0.5)) < len(outer(pts, 0.1, 0.05))
