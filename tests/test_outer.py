"""twin/outer.py: a few-faced polytope around a hull grown by a pad."""

import numpy as np
import pytest
from scipy.spatial import ConvexHull

from twin.outer import outer


def _shapes():
    rng = np.random.default_rng(3)
    t = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    cyl = np.vstack([np.c_[15 * np.cos(t), 15 * np.sin(t), np.full_like(t, z)] for z in (-20, 20)])
    tri = np.array([[0, 0, 0], [40, 0, 0], [0, 25, 0], [0, 0, 6], [40, 0, 6], [0, 25, 6]], float)  # a prism
    blob = rng.normal(size=(300, 3)) * [30, 12, 5]
    return {"cylinder": cyl, "prism": tri, "blob": blob}


def _support(pts, dirs):
    return (pts @ dirs.T).max(axis=0)


@pytest.mark.parametrize("name", ["cylinder", "prism", "blob"])
def test_it_contains_the_grown_hull_within_tol(name):
    pts, pad, tol = _shapes()[name], 0.1, 0.1
    v = outer(pts, pad, tol)
    rng = np.random.default_rng(0)
    dirs = rng.normal(size=(4000, 3))
    dirs /= np.linalg.norm(dirs, axis=1)[:, None]
    hull = ConvexHull(pts)
    dirs = np.vstack([dirs, hull.equations[:, :3]])
    grow = _support(v, dirs) - _support(pts, dirs)  # its support past the bare hull's
    assert grow.min() >= pad - 1e-9  # outside the hull grown by pad, in every direction
    over = v @ hull.equations[:, :3].T + hull.equations[:, 3]
    assert over.max() <= pad + tol + 1e-9  # no vertex past a facet plane by more than pad + tol


def test_a_prism_keeps_its_six_corners():
    assert len(outer(_shapes()["prism"], 0.1, 0.1)) == 6


def test_a_looser_tol_keeps_fewer_vertices():
    pts = _shapes()["cylinder"]
    assert len(outer(pts, 0.1, 0.5)) < len(outer(pts, 0.1, 0.05)) <= 2 * len(pts) + 8
