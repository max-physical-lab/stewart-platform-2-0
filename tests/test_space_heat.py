"""The heat field's geometry (space/refine.py, space/heat.py) on synthetic
meshes, no build needed (ported from tests/heat.test.mjs with the JS it
tested: web/control/refine.js, field.js)."""

import numpy as np

from space.collide import _bvh
from space.heat import Mesh, Probe
from space.refine import refine

V = lambda *x: np.array([*x, 0][:3] if len(x) == 2 else x, float)  # noqa: E731


def area(f):
    return 0.5 * np.linalg.norm(np.cross(f[1] - f[0], f[2] - f[0]))


def longest(f):
    return max(np.linalg.norm(f[0] - f[1]), np.linalg.norm(f[1] - f[2]), np.linalg.norm(f[2] - f[0]))


def test_a_sliver_is_cut_along_its_length_only_its_area_kept():
    sliver = np.array([V(0, 0), V(99, 0), V(99, 0.5)])
    [out] = refine([(sliver[None], lambda t, e: True)], 1.25, 10**6)
    assert all(longest(f) <= 1.25 + 1e-9 for f in out)
    assert abs(sum(area(f) for f in out) - area(sliver)) < 1e-6
    assert len(out) <= 260, len(out)  # bands: 128 × 2; longest-edge bisection alone makes 2187 (3^7)


def test_a_flat_cap_is_bisected_into_two_slivers():
    cap = np.array([V(0, 0), V(100, 0), V(50, 0.5)])  # cut into four: 4^7 = 16384 facets
    [out] = refine([(cap[None], lambda t, e: True)], 1.25, 10**6)
    assert all(longest(f) <= 1.25 + 1e-9 for f in out)
    assert abs(sum(area(f) for f in out) - area(cap)) < 1e-6
    assert len(out) <= 300, len(out)


def test_a_binding_budget_leaves_every_mesh_at_the_same_resolution():
    big, small = np.array([V(0, 0), V(100, 0), V(0, 100)]), np.array([V(0, 0), V(10, 0), V(0, 10)])
    out = refine([(small[None], lambda t, e: True), (big[None], lambda t, e: True)], 0.1, 2000)
    assert sum(len(f) for f in out) <= 2000
    ls, lb = (max(longest(f) for f in o) for o in out)
    assert lb / ls < 2.01 and ls / lb < 2.01, (ls, lb)


def test_keep_drops_pieces_before_they_are_cut():
    sq = np.array([V(0, 0), V(10, 0), V(0, 10)])
    [out] = refine([(sq[None], lambda t, e: t[:, 0].min() < 2)], 1, 10**6)
    assert len(out) and all(f[:, 0].min() < 2 for f in out)


def _mesh(P, F):
    P, F = np.asarray(P, float), np.asarray(F, np.int64)
    return Mesh(P, F, _bvh(P, F))


def wedge():
    """A triangular prism, apex half-angle ~10°, its ridge along z at the origin pointing +x; outward winding."""
    L, w, H = 20, 3.5, 10
    P = [[0, 0, -H], [-L, -w, -H], [-L, w, -H], [0, 0, H], [-L, -w, H], [-L, w, H]]
    quad = lambda a, b, c, d: [[a, b, c], [a, c, d]]  # noqa: E731
    return _mesh(P, [[0, 1, 2], [3, 5, 4], *quad(0, 3, 4, 1), *quad(1, 4, 5, 2), *quad(2, 5, 3, 0)])


def box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    P = [[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]  # index 4x + 2y + z
    F = [[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
         [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]]
    return _mesh(P, F)


def probe(m, zone=None):
    return Probe([(m, np.eye(3), np.zeros(3), zone)], np.eye(3), np.zeros(3))


def test_the_sign_holds_around_a_sharp_ridge():
    m = wedge()
    centroids = m.V[m.F].mean(1)
    assert ((m.N * (centroids - V(-12, 0, 0))).sum(1) > 0).all()  # wound outward
    pr = probe(m)
    for deg in (-75, -60, -40, 0, 40, 60, 75):  # outside, in the ridge's normal cone: the closest point is on it
        t = np.radians(deg)
        d = pr.signed(np.array([[0.5 * np.cos(t), 0.5 * np.sin(t), 1]]))[0]
        assert abs(d - 0.5) < 1e-4, (deg, d)
    assert (pr.signed(np.array([[-1, 0.05, 1], [-5, 0.5, -3], [-15, -2, 0]])) < 0).all()


def test_the_sign_holds_at_a_box_corner_and_on_its_faces():
    pr = probe(box((-1, -1, -1), (1, 1, 1)))
    out = np.array([[1.5, 1.5, 1.5], [0, 0, 1.4], [1.3, 0, 0], [1.2, 1.2, 0]])
    inside = np.array([[0, 0, 0.6], [0.9, 0.9, 0.9], [-0.5, 0.2, 0]])
    assert (pr.signed(out) > 0).all() and (pr.signed(inside) < 0).all()
    assert abs(pr.signed(np.array([[1.5, 1.5, 1.5]]))[0] - np.sqrt(3 * 0.25)) < 1e-6


def test_a_facet_reaching_out_of_a_bearing_zone_is_kept_one_wholly_inside_is_not():
    m = box((-1, -1, -2.5), (1, 1, -0.5))  # top face at z = -0.5
    zone = {"center": [26.7, 0, 0], "dir": [0, 0, 1], "radial": 25.0, "axial": 100.0}  # holds the centroid, not a
    big = np.array([V(0, 0), V(40, -20), V(40, 20)])
    assert probe(m, zone).keep(big, longest(big))
    small = np.array([V(0, 0), V(0.8, 0), V(0, 0.8)])
    assert probe(m).keep(small, longest(small))
    everything = {"center": [0, 0, 0], "dir": [0, 0, 1], "radial": 1e3, "axial": 1e3}
    assert not probe(m, everything).keep(small, longest(small))
