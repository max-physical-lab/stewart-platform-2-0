"""The heat field's geometry (space/heat.py, nbrefine.py, nbnear.py) on
synthetic meshes, no build needed."""

import numpy as np
import pytest

from space import nbrefine
from space.heat import COARSE, FADE, FAR, facets, geometry, signed
from space.nbnear import pack, surface

V = lambda *x: np.array([*x, 0][:3] if len(x) == 2 else x, float)
I, O = np.eye(3), np.zeros(3)


def area(f):
    return 0.5 * np.linalg.norm(np.cross(f[1] - f[0], f[2] - f[0]))


def longest(f):
    return max(np.linalg.norm(f[0] - f[1]), np.linalg.norm(f[1] - f[2]), np.linalg.norm(f[2] - f[0]))


def box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    P = [[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]  # index 4x + 2y + z
    F = [
        [0, 1, 3],
        [0, 3, 2],
        [4, 6, 7],
        [4, 7, 5],
        [0, 4, 5],
        [0, 5, 1],
        [2, 3, 7],
        [2, 7, 6],
        [0, 2, 6],
        [0, 6, 4],
        [1, 5, 7],
        [1, 7, 3],
    ]
    return np.array(P, float), np.array(F)


def wedge():
    """A triangular prism, apex half-angle ~10°, its ridge along z at the origin pointing +x; outward winding."""
    L, w, H = 20, 3.5, 10
    P = [[0, 0, -H], [-L, -w, -H], [-L, w, -H], [0, 0, H], [-L, -w, H], [-L, w, H]]
    quad = lambda a, b, c, d: [[a, b, c], [a, c, d]]
    return np.array(P, float), np.array([[0, 1, 2], [3, 5, 4], *quad(0, 3, 4, 1), *quad(1, 4, 5, 2), *quad(2, 5, 3, 0)])


def one(mesh, zone=None, jobs=1):
    """G: each of `jobs` parts (world frame) against the mesh."""
    return geometry([([(0, I, O, zone)], I, O)] * jobs, pack([surface(*mesh)]))


FLOOR = box((-10, -10, -1.5), (110, 110, -0.5))  # every point of z = 0 over [0, 100]² within 0.5 mm: all kept


def test_a_sliver_is_cut_along_its_length_only_its_area_kept():
    sliver = np.array([V(0, 0), V(99, 0), V(99, 0.5)])
    [out] = facets([sliver[None]], one(FLOOR), 1.25, 10**6)
    assert all(longest(f) <= 1.25 + 1e-9 for f in out)
    assert abs(sum(area(f) for f in out) - area(sliver)) < 1e-6
    assert len(out) <= 260, len(out)  # bands: 128 × 2; longest-edge bisection alone makes 2187 (3^7)


def test_a_flat_cap_is_bisected_into_two_slivers():
    cap = np.array([V(0, 0), V(100, 0), V(50, 0.5)])  # cut into four: 4^7 = 16384 facets
    [out] = facets([cap[None]], one(FLOOR), 1.25, 10**6)
    assert all(longest(f) <= 1.25 + 1e-9 for f in out)
    assert abs(sum(area(f) for f in out) - area(cap)) < 1e-6
    assert len(out) <= 300, len(out)


def test_a_binding_budget_leaves_every_mesh_at_the_same_resolution():
    big, small = np.array([V(0, 0), V(100, 0), V(0, 100)]), np.array([V(0, 0), V(10, 0), V(0, 10)])
    out = facets([small[None], big[None]], one(FLOOR, jobs=2), 0.1, 2000)
    assert sum(len(f) for f in out) <= 2000
    ls, lb = (max(longest(f) for f in o) for o in out)
    assert lb / ls < 2.01 and ls / lb < 2.01, (ls, lb)


def test_keep_drops_pieces_before_they_are_cut():
    sq = np.array([V(0, 0), V(10, 0), V(0, 10)])
    wall = box((-20, -20, -5), (-2, 20, 5))  # its face x = -2: within FADE of x < 2 only
    [out] = facets([sq[None]], one(wall), 1, 10**6)
    assert len(out) and all(f[:, 0].min() < 2 + 1 + 1e-9 for f in out)  # within a facet's edge of reach
    assert max(f[:, 0].max() for f in out) < 4, "pieces past reach were cut, not dropped"


RIDGE = [np.radians(d) for d in (-75, -60, -40, 0, 40, 60, 75)]  # outside, in the wedge ridge's normal cone


def test_the_sign_holds_around_a_sharp_ridge():
    P, F = wedge()
    T = P[F]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    assert ((n * (T.mean(1) - V(-12, 0, 0))).sum(1) > 0).all()  # wound outward
    G = one((P, F))
    d = signed(np.array([[0.5 * np.cos(t), 0.5 * np.sin(t), 1] for t in RIDGE]), 0, G)  # the closest point on the ridge
    assert np.allclose(d, 0.5, atol=1e-4), d
    assert (signed(np.array([[-1, 0.05, 1], [-5, 0.5, -3], [-15, -2, 0]]), 0, G) < 0).all()


def test_the_sign_holds_at_a_box_corner_and_on_its_faces():
    G = one(box((-1, -1, -1), (1, 1, 1)))
    out = np.array([[1.5, 1.5, 1.5], [0, 0, 1.4], [1.3, 0, 0], [1.2, 1.2, 0]])
    inside = np.array([[0, 0, 0.6], [0.9, 0.9, 0.9], [-0.5, 0.2, 0]])
    assert (signed(out, 0, G) > 0).all() and (signed(inside, 0, G) < 0).all()
    assert abs(signed(np.array([[1.5, 1.5, 1.5]]), 0, G)[0] - np.sqrt(3 * 0.25)) < 1e-6


def test_the_sign_holds_where_a_render_mesh_repeats_its_corners():
    P, F = wedge()
    G = one((P[F].reshape(-1, 3), np.arange(3 * len(F)).reshape(-1, 3)))  # a vertex per face: welded by position
    d = signed(np.array([[0.5 * np.cos(t), 0.5 * np.sin(t), 1] for t in RIDGE]), 0, G)
    assert np.allclose(d, 0.5, atol=1e-4), (
        d
    )  # unwelded, the edge's pseudo-normal is one face's: +40°, +60°, +75° read -0.5


def test_the_sign_holds_past_a_sharp_corner():
    h = 10  # a needle: its apex's faces stand nearly upright, their own normals point sideways
    P = np.array([[0, 0, h], [1, 0, 0], [-0.5, 0.866, 0], [-0.5, -0.866, 0]], float)
    G = one((P, np.array([[0, 1, 2], [0, 2, 3], [0, 3, 1], [1, 3, 2]])))
    above = np.array(
        [[0.05 * np.cos(a), 0.05 * np.sin(a), h + 0.5] for a in np.linspace(0, 2 * np.pi, 12, endpoint=False)]
    )
    d = signed(above, 0, G)
    assert (d > 0).all() and np.allclose(d, np.linalg.norm(above - P[0], axis=1), atol=1e-6), d


def test_a_point_in_a_partners_bearing_zone_has_no_distance_to_it():
    m = box((-1, -1, -1), (1, 1, 1))
    zone = {"center": [0, 0, 0], "dir": [0, 0, 1], "radial": 5.0, "axial": 5.0}
    X = np.array([[0, 0, 1.5], [0, 0, 0.5], [9, 0, 0]])
    d = signed(X, 0, one(m, zone))
    assert d[0] == d[1] == FAR and d[2] == pytest.approx(8)  # held by the zone; outside it, measured


def keep(G, T):
    w, m, out, stack = np.empty(3), np.empty(3), np.empty((2, 3)), np.empty(256, np.int64)
    return nbrefine.keep(G, 0, np.asarray(T, float), longest(T), FADE, COARSE, m, w, stack, out)


def test_a_facet_reaching_out_of_a_bearing_zone_is_kept_one_wholly_inside_is_not():
    m = box((-1, -1, -2.5), (1, 1, -0.5))  # top face at z = -0.5
    zone = {"center": [26.7, 0, 0], "dir": [0, 0, 1], "radial": 25.0, "axial": 100.0}  # holds the centroid, not a
    big = np.array([V(0, 0), V(40, -20), V(40, 20)])
    assert keep(one(m, zone), big)
    small = np.array([V(0, 0), V(0.8, 0), V(0, 0.8)])
    assert keep(one(m), small)
    everything = {"center": [0, 0, 0], "dir": [0, 0, 1], "radial": 1e3, "axial": 1e3}
    assert not keep(one(m, everything), small)


def test_unique_rows_groups_the_bit_equal_rows_and_maps_each_row_to_its_group():
    from space.nbnear import unique_rows

    X = np.random.default_rng(0).integers(0, 5, size=(400, 3)).astype(np.int64)
    U, inv = unique_rows(X)
    assert U[inv.ravel()].tobytes() == X.tobytes()
    assert len(U) == len(np.unique(X, axis=0))
    F = np.round(np.random.default_rng(1).normal(size=(300, 3)), 1)
    F[::7] = F[0]
    F[1], F[2] = (
        [0.0, -0.0, 0.0],
        [0.0, 0.0, 0.0],
    )  # -0.0 and 0.0 are two groups by bits (np.unique merges them): the docstring's claim
    U, inv = unique_rows(F)
    assert U[inv.ravel()].tobytes() == F.tobytes()
    assert len(U) == len({r.tobytes() for r in F})


def test_the_base64_in_pieces_is_the_base64_of_the_whole_array():
    import base64

    from space.heat import B64_ROWS, b64

    for a in (
        np.random.default_rng(2).normal(size=(2 * B64_ROWS + 5, 3)),
        np.random.default_rng(3).normal(size=2 * B64_ROWS + 1),
    ):
        assert b64(a) == base64.b64encode(np.ascontiguousarray(a, np.float32).tobytes()).decode()
