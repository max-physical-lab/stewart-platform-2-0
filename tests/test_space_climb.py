"""The climbed support point (space/nbclimb.py) is the scan's (nbgeom._farthest: the first vertex of the
largest height), on every certificate hull of the assembly, from any start: random directions, the axes (the
CAD hulls' faces square to them tie), the hulls' facet normals (a face's vertices tie) and the sums of two
adjacent facets' normals (an edge's tie), each also negated and nudged by an ulp-sized turn."""

import numpy as np
import pytest
from scipy.spatial import ConvexHull, QhullError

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
    nb = hull.neighbors  # facet j's neighbour across each of its edges
    edge = (n[:, None] + n[nb]).reshape(-1, 3)
    edge = edge[np.linalg.norm(edge, axis=1) > 1e-9]
    d = np.concatenate([rng.normal(size=(200, 3)), np.eye(3), n, edge])
    d = np.concatenate([d, -d])
    return np.concatenate([d, d + rng.normal(size=d.shape) * 1e-15])


def _climbs(P):
    """A part climbs iff qhull keeps every one of its points as a vertex. Repeats nbclimb.Graph's criterion,
    so the check below catches a flag that diverges from it, not a wrong criterion."""
    try:
        return len(ConvexHull(P).vertices) == len(P)
    except QhullError:
        return False


def test_every_hull_climbs_to_the_scans_vertex(drift):
    H, off, G = drift.cH, drift.coff, drift.cgraph
    assert [bool(G.ok[p]) for p in range(len(off) - 1)] == [_climbs(H[int(off[p]):int(off[p + 1])]) for p in range(len(off) - 1)]
    # measured regression value: 251 of 254 parts climb at the 108.6 mm build; guards the share that falls back to the scan
    assert G.ok.mean() > 0.98, (int(G.ok.sum()), len(off) - 1)
    rng = np.random.default_rng(5)
    checked = 0
    for p in range(len(off) - 1):
        lo, hi = int(off[p]), int(off[p + 1])
        if hi - lo < 4 or not G.ok[p]:  # a part qhull does not climb is scanned (climb's first test)
            continue
        for n in _directions(H[lo:hi], rng):
            want = _farthest(H, lo, hi, *n)
            for j in (lo, hi - 1, int(rng.integers(lo, hi)), want):
                assert climb(H, lo, hi, p, j, *n, *G.args) == want, (p, n.tolist(), j)
            checked += 1
    assert checked >= 800 * G.ok.sum()


def test_a_nan_direction_or_a_start_outside_scans(drift):
    H, off, G = drift.cH, drift.coff, drift.cgraph
    p = int(np.flatnonzero(G.ok)[0])
    lo, hi = int(off[p]), int(off[p + 1])
    assert climb(H, lo, hi, p, lo, np.nan, 0.0, 1.0, *G.args) == _farthest(H, lo, hi, np.nan, 0.0, 1.0) == lo
    assert climb(H, lo, hi, p, hi, 0.3, -0.2, 0.9, *G.args) == _farthest(H, lo, hi, 0.3, -0.2, 0.9)
