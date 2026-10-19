"""twin/proxies.py: a hull split into slabs, or cut at its steps, keeps the whole part."""

import numpy as np
from scipy.spatial import ConvexHull, Delaunay

from twin.proxies import _split, _steps


def _dumbbell():
    """Two blobs and a bar between them, a triangle soup (vertices, triangles)."""
    rng = np.random.default_rng(5)
    parts, base = [], 0
    for c, s in (((-60, 0, 0), (12, 10, 9)), ((60, 5, 0), (10, 14, 8)), ((0, 2, 0), (60, 3, 3))):
        p = rng.normal(size=(80, 3)) * s + c
        h = ConvexHull(p)
        parts.append((p, h.simplices + base))
        base += len(p)
    return np.vstack([p for p, _ in parts]), np.vstack([f for _, f in parts])


def _held(pts, faces, cut) -> bool:
    """Whether the pieces' hulls hold every point of the surface (sampled)."""
    pieces = [Delaunay(p) for p in cut]
    rng = np.random.default_rng(0)
    u = rng.random((len(faces), 40, 2))
    u[u.sum(-1) > 1] = 1 - u[u.sum(-1) > 1]
    a, b, c = (pts[faces[:, k]][:, None] for k in range(3))
    sample = (a + u[..., :1] * (b - a) + u[..., 1:] * (c - a)).reshape(-1, 3)
    held = np.zeros(len(sample), bool)
    for d in pieces:
        held |= d.find_simplex(sample, tol=1e-9) >= 0
    return bool(held.all())


def test_the_pieces_hold_every_point_of_the_surface():
    pts, faces = _dumbbell()
    assert _held(pts, faces, _split(pts, faces, 4))


def _stepped():
    """An L along z: a 40 × 20 base 10 high, a 10 × 20 prong on it to z 30,
    tilted (its axis w); a triangle soup of the two boxes."""
    box = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float)
    h = ConvexHull(box)
    base, prong = box * [40, 20, 10], box * [10, 20, 20] + [0, 0, 10]
    c, s_ = np.cos(0.3), np.sin(0.3)
    R = np.array([[1, 0, 0], [0, c, -s_], [0, s_, c]])
    return np.vstack([base, prong]) @ R.T, np.vstack([h.simplices, h.simplices + 8]), R[:, 2], R


def test_a_stepped_part_is_cut_at_its_step_and_its_corner_stays_empty():
    pts, faces, w, R = _stepped()
    cut = _steps(pts, faces, w)
    assert len(cut) == 2 and _held(pts, faces, cut)
    corner = R @ [20, 10, 15]  # beside the prong, above the base: inside the L's hull
    assert Delaunay(pts).find_simplex(corner) >= 0
    assert all(Delaunay(p).find_simplex(corner) < 0 for p in cut)


def test_a_piece_is_a_quarter_of_the_part_along_its_long_axis():
    pts, faces = _dumbbell()
    ax = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)[2][0]
    span = np.ptp(pts @ ax)
    assert all(np.ptp(p @ ax) <= span / 4 + 1e-9 for p in _split(pts, faces, 4))
