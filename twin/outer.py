"""A convex polytope that contains a point set's hull grown by a pad, within
a tolerance of it (contact proxies, twin/proxies.py).

A proxy's surface must lie outside its part's by the tessellation's chord
error (PAD) for contacts to stay conservative. MuJoCo can grow a pair by a
`margin`, but MJX does not implement one between meshes, so the proxy is
grown instead: `outer` keeps some of the hull's own facet planes, each
pushed out by `pad`. Every kept plane supports the hull grown by pad, so
their intersection contains it whichever are kept. It starts from the
points' principal box (each face at the points' support plus pad, there to
bound it) and adds, one at a time, the facet plane the current polytope
oversteps most, until no vertex lies more than `tol` outside any grown
facet plane; then drops the box faces that are not needed for that. The
result is within tol (along the facet normals) of the hull grown by pad
and outside it everywhere; its corners stay sharp where a margin would
round them (adding edge and vertex planes moved no release rest:
docs/simulation.md). Units: the points' (mm in twin/proxies.py).
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import ConvexHull, HalfspaceIntersection, QhullError

MAX_PLANES = 400  # a hull's facets are fewer; a guard against a non-terminating loop


def _vertices(planes: np.ndarray, inside: np.ndarray, reach: float) -> np.ndarray | None:
    """Vertices of {x: n·x ≤ h} for rows (n, h), an interior point given;
    None if it reaches farther than `reach` from that point (unbounded: qhull
    puts the vertices at infinity near 1e16)."""
    try:
        with np.errstate(divide="ignore", invalid="ignore"):  # parallel planes: dual point at infinity
            v = HalfspaceIntersection(np.hstack([planes[:, :3], -planes[:, 3:]]), inside).intersections
    except QhullError:
        return None
    if not np.isfinite(v).all() or np.abs(v - inside).max() > reach:
        return None
    return v[ConvexHull(v).vertices]


def _excess(v: np.ndarray, cand: np.ndarray) -> np.ndarray:
    """(vertices, facets): how far each vertex lies outside each grown facet plane."""
    return v @ cand[:, :3].T - cand[:, 3]


def outer(points: np.ndarray, pad: float, tol: float) -> np.ndarray:
    """Vertices of a convex polytope ⊇ hull(points) ⊕ ball(pad), within tol of it."""
    pts = np.asarray(points, float)
    hull = ConvexHull(pts)
    cand = np.hstack([hull.equations[:, :3], (pad - hull.equations[:, 3])[:, None]])  # n·x ≤ support + pad
    c = pts.mean(axis=0)
    axes = np.linalg.svd(pts - c, full_matrices=False)[2]
    box = np.vstack([axes, -axes])
    planes = np.hstack([box, ((pts @ box.T).max(axis=0) + pad)[:, None]])
    inside = pts[hull.vertices].mean(axis=0)
    reach = 2 * np.abs(pts - inside).max() + 2 * pad + tol  # past it: unbounded
    for _ in range(MAX_PLANES):
        v = _vertices(planes, inside, reach)
        over = _excess(v, cand)
        k = np.unravel_index(np.argmax(over), over.shape)
        if over[k] <= tol:
            break
        planes = np.vstack([planes, cand[k[1]]])
    else:
        raise RuntimeError(f"outer: {len(planes)} planes and still beyond tol {tol}")
    for i in reversed(range(len(box))):  # the box faces, last to first
        trial = np.delete(planes, i, axis=0)
        w = _vertices(trial, inside, reach)
        if w is not None and _excess(w, cand).max() <= tol:
            planes, v = trial, w
    return v
