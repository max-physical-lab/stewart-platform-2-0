"""The climbed support point (space/nbclimb.py) is the scan's (nbgeom._farthest: the first vertex of the
largest height), on every certificate hull of the assembly, from any start: random directions, the axes, and
the hulls' own facet normals and edge directions (where heights tie: a face or an edge square to the
direction), each also negated and nudged by an ulp-sized turn."""

import numpy as np
import pytest
from scipy.spatial import ConvexHull

from space.collide import Collider
from space.drift import Drift
from space.nbclimb import climb
from space.nbgeom import _farthest
from space.scene import load_scene


@pytest.fixture(scope="module")
def drift():
    return Drift(Collider(load_scene()))


def _directions(V, rng):
    hull = ConvexHull(V)
    n = hull.equations[:, :3]
    edges = np.concatenate([V[s[:, 1]] - V[s[:, 0]] for s in (hull.simplices[:, [0, 1]], hull.simplices[:, [1, 2]])])
    edges = edges[np.linalg.norm(edges, axis=1) > 0]
    edges /= np.linalg.norm(edges, axis=1, keepdims=True)
    m = min(len(n), len(edges), 100)
    d = np.concatenate([rng.normal(size=(200, 3)), np.eye(3), n, edges[:200], np.cross(n[:m], edges[:m])])
    d = np.concatenate([d, -d])
    return np.concatenate([d, d + rng.normal(size=d.shape) * 1e-15])


def test_every_hull_climbs_to_the_scans_vertex(drift):
    H, off, G = drift.cH, drift.coff, drift.cgraph
    assert G.ok.sum() >= len(off) - 2, "nearly every part's hull climbs (one flat part may be scanned)"
    rng = np.random.default_rng(5)
    checked = 0
    for p in range(len(off) - 1):
        lo, hi = int(off[p]), int(off[p + 1])
        if hi - lo < 4:
            continue
        for n in _directions(H[lo:hi], rng):
            want = _farthest(H, lo, hi, *n)
            for j in (lo, hi - 1, int(rng.integers(lo, hi)), want):
                assert climb(H, lo, hi, p, j, *n, *G.args) == want, (p, n.tolist(), j)
            checked += 1
    assert checked > 50_000


def test_a_nan_direction_or_a_start_outside_scans(drift):
    H, off, G = drift.cH, drift.coff, drift.cgraph
    p = int(np.flatnonzero(G.ok)[0])
    lo, hi = int(off[p]), int(off[p + 1])
    assert climb(H, lo, hi, p, lo, np.nan, 0.0, 1.0, *G.args) == _farthest(H, lo, hi, np.nan, 0.0, 1.0) == lo
    assert climb(H, lo, hi, p, hi, 0.3, -0.2, 0.9, *G.args) == _farthest(H, lo, hi, 0.3, -0.2, 0.9)
