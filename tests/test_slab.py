"""twin/slab.py on plates drawn here: the prisms cover the plate and reach
at most SAG past it (a hole, a notch, a concave arc stay open)."""

from __future__ import annotations

import numpy as np
import pytest
from matplotlib.path import Path
from scipy.spatial import Delaunay

from twin.slab import SAG, prisms

H = 3.0  # mm: thickness


def _ears(loop: np.ndarray) -> list[tuple]:
    """A simple polygon (CCW, (n, 2)) as triangles, ear clipping."""
    idx, out = list(range(len(loop))), []
    while len(idx) > 3:
        for k in range(len(idx)):
            i, j, l = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = loop[i], loop[j], loop[l]
            if (b - a)[0] * (c - a)[1] - (b - a)[1] * (c - a)[0] <= 1e-12:
                continue  # reflex
            tri = Path([a, b, c])
            if any(tri.contains_point(loop[m], radius=-1e-9) for m in idx if m not in (i, j, l)):
                continue
            out.append((i, j, l))
            idx.pop(k)
            break
        else:
            raise ValueError("no ear")
    return out + [tuple(idx)]


def _extrude(loop: np.ndarray, tris) -> tuple[np.ndarray, np.ndarray]:
    n = len(loop)
    V = np.vstack([np.c_[loop, np.zeros(n)], np.c_[loop, np.full(n, H)]])
    F = np.array([t for t in tris] + [tuple(n + i for i in t) for t in tris])
    return V, F


def _arc(c, r, a0, a1, k):
    t = np.radians(np.linspace(a0, a1, k))
    return np.c_[c[0] + r * np.cos(t), c[1] + r * np.sin(t)]


def _reach(prism: np.ndarray, inside, loops) -> float:
    """How far the prism's cap reaches past the plate (outline `loops`), sampled every 0.05 mm."""
    q = prism[prism[:, 2] > H / 2][:, :2]
    c = q.mean(0)
    loop = q[np.argsort(np.arctan2(*(q - c).T[::-1]))]
    lo, hi = loop.min(0), loop.max(0)
    g = np.stack(np.meshgrid(*(np.arange(lo[k], hi[k] + 0.05, 0.05) for k in range(2))), -1).reshape(-1, 2)
    g = g[Path(loop).contains_points(g, radius=1e-9)]
    g = g[~inside(g)]
    if not len(g):
        return 0.0
    a = np.vstack(loops)
    b = np.vstack([np.roll(lp, -1, 0) for lp in loops])
    t = np.clip(((g[:, None] - a) * (b - a)).sum(-1) / ((b - a) ** 2).sum(-1), 0, 1)
    return float(np.linalg.norm(g[:, None] - (a + t[..., None] * (b - a)), axis=-1).min(1).max())


NOTCH = np.vstack([[[0, 0], [60, 0], [60, 40]], _arc((30, 40), 12, 0, -180, 40), [[0, 40]]])
ELL = np.array([[0, 0], [40, 0], [40, 10], [10, 10], [10, 40], [0, 40]], float)


@pytest.mark.parametrize("loop", [NOTCH, ELL], ids=["concave arc", "L"])
def test_prisms_cover_a_plate_and_reach_at_most_sag_past_it(loop):
    V, F = _extrude(loop, _ears(loop))
    out = prisms(V, F)
    inside = lambda g: Path(loop).contains_points(g, radius=1e-6)
    assert max(_reach(p, inside, [loop]) for p in out) <= SAG + 0.05


def test_a_hole_stays_open():
    """A plate with a hole, its cap triangulated (Delaunay) so that a merge
    whose own corners all lie on its hull would still swallow the hole: only
    the hole's corners, inside that hull, show it (a check that measured the
    merged triangles' corners alone covered it)."""
    outer = np.array([[0, 0], [40, 0], [40, 40], [0, 40]], float)
    hole = np.array([[14, 14], [17, 14], [17, 17], [14, 17]], float)
    pts = np.vstack([outer, hole, [[20, 8]]])
    tris = []
    for t in Delaunay(pts).simplices:
        cx, cy = pts[t].mean(0)
        if not Path(hole).contains_point((cx, cy)):
            tris.append(tuple(t))
    n = len(pts)
    V = np.vstack([np.c_[pts, np.zeros(n)], np.c_[pts, np.full(n, H)]])
    F = np.array(tris + [tuple(n + i for i in t) for t in tris])
    out = prisms(V, F)
    inside = lambda g: Path(outer).contains_points(g, radius=1e-6) & ~Path(hole).contains_points(g, radius=-1e-6)
    assert max(_reach(p, inside, [outer, hole]) for p in out) <= SAG + 0.05
