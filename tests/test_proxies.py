"""twin/proxies.py: a hull split into slabs keeps the whole part."""

import numpy as np
from scipy.spatial import ConvexHull, Delaunay

from twin.proxies import _split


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


def test_the_pieces_hold_every_point_of_the_surface():
    pts, faces = _dumbbell()
    pieces = [Delaunay(p) for p in _split(pts, faces, 4)]
    rng = np.random.default_rng(0)
    u = rng.random((len(faces), 40, 2))
    u[u.sum(-1) > 1] = 1 - u[u.sum(-1) > 1]
    a, b, c = (pts[faces[:, k]][:, None] for k in range(3))
    sample = (a + u[..., :1] * (b - a) + u[..., 1:] * (c - a)).reshape(-1, 3)
    held = np.zeros(len(sample), bool)
    for d in pieces:
        held |= d.find_simplex(sample, tol=1e-9) >= 0
    assert held.all()


def test_a_piece_is_a_quarter_of_the_part_along_its_long_axis():
    pts, faces = _dumbbell()
    ax = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)[2][0]
    span = np.ptp(pts @ ax)
    assert all(np.ptp(p @ ax) <= span / 4 + 1e-9 for p in _split(pts, faces, 4))
