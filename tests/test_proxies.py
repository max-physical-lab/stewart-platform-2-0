"""twin/cuts.py: a hull split into slabs, or cut at its steps, keeps the whole part."""

import numpy as np
import pytest
from scipy.spatial import ConvexHull, Delaunay

from scipy.spatial.transform import Rotation

from twin.cuts import split, steps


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
    assert _held(pts, faces, split(pts, faces, 4))


def _stepped(R, base=10.0004):
    """An L along R's z: a 40 × 20 base `base` high, a 10 × 20 prong on it to
    z 30, turned by R; a triangle soup of the two boxes, faces outward."""
    box = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float)
    h = ConvexHull(box)
    f = np.array([s if np.cross(*box[s[1:]] - box[s[0]]) @ (box[s].mean(0) - 0.5) > 0 else s[::-1]
                  for s in h.simplices])
    lower, upper = box * [40, 20, base], box * [10, 20, 30 - base] + [0, 0, base]
    return np.vstack([lower, upper]) @ R.T, np.vstack([f, f + 8])


@pytest.mark.parametrize("seed", range(20))
def test_a_stepped_part_is_cut_at_its_step_and_its_corner_stays_empty(seed):
    """Any turn (float noise on the step's face), its face off the 0.001 grid,
    the step facing up or down (the L upside down)."""
    R = Rotation.random(random_state=seed).as_matrix()
    pts, faces = _stepped(R)
    for w in (R[:, 2], -R[:, 2]):
        cut = steps(pts, faces, w)
        assert len(cut) == 2 and _held(pts, faces, cut)
        corner = R @ [20, 10, 15]  # beside the prong, above the base: inside the L's hull
        assert Delaunay(pts).find_simplex(corner) >= 0
        assert all(Delaunay(p).find_simplex(corner) < 0 for p in cut)
        assert max(np.ptp(p @ R[:, 2]) for p in cut) < 30 - 10.0004 + 2e-3  # the prong's piece: the prong
