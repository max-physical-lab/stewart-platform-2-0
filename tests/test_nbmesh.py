"""space/nbmesh.py (the collider's compiled mesh queries) answers what coal answered: the distance and its closest points, the within-margin
boolean, the contacts a pair's triangles make, a point's distance to a mesh. coal is the oracle here (it is no longer the runtime's)."""

from __future__ import annotations

from typing import cast

import coal
import numpy as np
import pytest
from scipy.spatial import ConvexHull

from space import nbmesh, nbobb, nbtree
from space.tritri import segments

RNG = np.random.default_rng(7)


def _blob(n: int, seed: int, rough: float = 0.35):
    """A closed, bumpy mesh: the hull of n points about a sphere of radius ~10 (V n×3, F m×3 facing out)."""
    r = np.random.default_rng(seed)
    p = r.normal(size=(n, 3))
    p = p / np.linalg.norm(p, axis=1, keepdims=True) * (10 + rough * r.normal(size=(n, 1)))
    h = ConvexHull(p)
    F = h.simplices.copy()
    flip = np.einsum("ij,ij->i", np.cross(p[F[:, 1]] - p[F[:, 0]], p[F[:, 2]] - p[F[:, 0]]), p[F[:, 0]] - p.mean(0)) < 0
    F[flip] = F[flip][:, [0, 2, 1]]
    return p, F


def _bvh(V, F):
    m = coal.BVHModelOBBRSS()
    m.beginModel(len(F), len(V))
    m.addVertices(V)
    m.addTriangles(F)
    m.endModel()
    return m


def _boxes(T):
    return nbobb.fit(T[0], T[1], T[2])


def _pack(*meshes):
    return nbtree.pack([nbtree.build(V, F) for V, F in meshes])


def _pose(seed: int, reach: float):
    """k's placement in i's frame: a random rotation, a shift of reach (mm) to either side."""
    r = np.random.default_rng(seed)
    q, _ = np.linalg.qr(r.normal(size=(3, 3)))
    q *= np.sign(np.linalg.det(q))
    v = r.normal(size=3)
    return q, v / np.linalg.norm(v) * reach


def _coal_distance(bi, bk, R, t):
    req, res = coal.DistanceRequest(), coal.DistanceResult()
    coal.distance(bi, coal.Transform3s(), bk, coal.Transform3s(R, t), req, res)
    return res.min_distance, np.array(res.getNearestPoint1()), np.array(res.getNearestPoint2())


def _coal_within(bi, bk, R, t, margin):
    req, res = coal.CollisionRequest(), coal.CollisionResult()
    req.security_margin, req.num_max_contacts, req.enable_contact = margin, 1, False
    coal.collide(bi, coal.Transform3s(), bk, coal.Transform3s(R, t), req, res)
    return res.isCollision()


@pytest.fixture(scope="module")
def pair():
    A, B = _blob(400, 1), _blob(500, 2)
    return A, B, _bvh(*A), _bvh(*B), _pack(A, B)


def _near(T: nbtree.Packed, R, t, cap=np.inf, early=False):
    pa, pb = np.empty(3), np.empty(3)
    d = nbmesh.nearest(*T[:7], *_boxes(T), T[7][1], T[7][0], R, t, cap, early, pa, pb)  # part 1 carried into part 0's frame
    return d, pa, pb


@pytest.mark.parametrize("reach", [4.0, 14.0, 19.0, 20.0, 21.0, 22.5, 26.0, 40.0])
def test_the_distance_and_its_closest_points_are_coals(pair, reach):
    (VA, FA), (VB, FB), bi, bk, T = pair
    T = cast(nbtree.Packed, T)
    for s in range(40):
        R, t = _pose(s * 31 + int(reach * 10), reach)
        d, pa, pb = _near(T, R, t)
        c, ca, cb = _coal_distance(bi, bk, R, t)
        if c > 1e-9:
            assert d == pytest.approx(c, abs=1e-7), (reach, s)
            assert np.linalg.norm(pb - cb) < 1e-5 + 1e-6 * d or abs(np.linalg.norm(pa - pb) - d) < 1e-7  # the points realise d
            assert np.linalg.norm(pa - pb) == pytest.approx(d, abs=1e-7)
        else:
            assert d <= 1e-9, (reach, s, c, d)


@pytest.mark.parametrize("margin", [0.0, 0.3, 1.0, 5.0])
def test_within_is_coals_collision_at_a_margin(pair, margin):
    _, _, bi, bk, T = pair
    T = cast(nbtree.Packed, T)
    n = 0
    for s in range(300):
        R, t = _pose(s, 16.0 + (s % 17) * 0.9)
        d, _, _ = _near(T, R, t, margin, True)
        got = d <= margin
        assert got == _coal_within(bi, bk, R, t, margin), (margin, s)
        n += got
    assert 15 < n < 285  # the poses straddle the margin: both answers asked


def test_a_cap_below_the_distance_finds_nothing(pair):
    _, _, _, bk, T = pair
    T = cast(nbtree.Packed, T)
    R, t = _pose(3, 30.0)
    d, _, _ = _near(T, R, t)
    assert np.isinf(_near(T, R, t, d - 0.5)[0]) and _near(T, R, t, d + 0.5)[0] == pytest.approx(d)


def test_the_touching_triangles_are_the_penetrating_ones_coal_finds(pair):
    (VA, FA), (VB, FB), bi, bk, T = pair
    T = cast(nbtree.Packed, T)
    out = np.empty((5000, 2), np.int64)
    hits = 0
    for s in range(120):
        R, t = _pose(1000 + s, 13 + (s % 7))
        n = nbmesh.touching(*T[:7], *_boxes(T), T[7][1], T[7][0], R, t, nbmesh.EPS, out)
        assert n <= len(out)
        pts = T[0]
        Ta = pts[out[:n, 0, None] + np.arange(3)] @ R.T + t  # k's, carried into i's frame
        Tb = pts[out[:n, 1, None] + np.arange(3)]
        s_nb, _, hit_nb = segments(Ta, Tb)
        req, res = coal.CollisionRequest(), coal.CollisionResult()
        req.num_max_contacts, req.enable_contact = 1 << 20, False
        coal.collide(bi, coal.Transform3s(), bk, coal.Transform3s(R, t), req, res)
        cs = res.getContacts() if res.isCollision() else []
        Tc = VB[FB[[c.b2 for c in cs]]] @ R.T + t if cs else np.zeros((0, 3, 3))
        Ti = VA[FA[[c.b1 for c in cs]]] if cs else np.zeros((0, 3, 3))
        _, _, hit_c = segments(Tc, Ti) if cs else (0, 0, np.zeros(0, bool))
        assert int(hit_nb.sum()) == int(np.asarray(hit_c).sum()), s
        hits += int(hit_nb.sum() > 0)
    assert hits > 20


def test_a_points_distance_to_a_mesh_is_coals(pair):
    (VA, FA), _, bi, _, T = pair
    T = cast(nbtree.Packed, T)
    X = np.random.default_rng(5).uniform(-15, 15, (200, 3))
    got = np.empty(len(X))
    nbmesh.to_points(*T[:7], T[7][0], X, got)
    point = coal.Sphere(1e-9)
    for x, g in zip(X, got, strict=True):
        req, res = coal.DistanceRequest(), coal.DistanceResult()
        coal.distance(point, coal.Transform3s(np.eye(3), x), bi, coal.Transform3s(), req, res)
        assert g == pytest.approx(abs(res.min_distance), abs=1e-6)


def test_two_triangles_that_cross_are_at_distance_zero():
    A = np.array([[-1.0, -1, 0], [1, -1, 0], [0, 1, 0]])
    B = np.array([[0.0, -0.2, -1], [0.0, -0.2, 1], [0.0, 0.8, 0]])  # pierces A's face; no corner or edge of either is near
    pa, pb, w = np.empty(3), np.empty(3), np.empty(6)
    assert nbmesh.tri_dist(A, B, pa, pb, w) == 0.0
    assert nbmesh.tri_dist(A, B + [0, 0, 2.0], pa, pb, w) == pytest.approx(1.0)
