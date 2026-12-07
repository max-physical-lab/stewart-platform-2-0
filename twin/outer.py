"""A convex polytope that contains a point set's hull grown by a pad, within
a tolerance of it (contact proxies, twin/proxies.py).

A proxy's surface must lie outside its part's by the tessellation's chord
error (PAD) for contacts to stay conservative. MuJoCo can grow a pair by a
`margin`, but MJX does not implement one between meshes, so the proxy is
grown instead: `outer` intersects planes, each supporting the hull
grown by pad (its normal u at the hull's support along u plus pad), so the
intersection contains it whichever are kept. It starts from the points'
principal box and adds, round by round, the planes that cut off the
polytope's vertices farthest out (u from a vertex's closest point on the
hull; farthest first, skipping a vertex a plane of the round cut off),
until every vertex lies within pad + tol of the hull; then drops the box
faces that are not needed for that. A convex polytope whose vertices all
lie in the hull grown by pad + tol lies in it entirely, so the result is
within tol (Hausdorff) of the hull grown by pad and outside it everywhere:
a sharp corner is bevelled where a facet plane pushed out by pad would
overshoot it by pad/sin(θ/2) (a thin wedge: 1.6 mm at pad 0.1). As many
planes as tol needs: a curved part's count grows as tol shrinks toward its
tessellation's own facets (a proxy's tol is its Rule's). Units: the points'
(mm in twin/proxies.py).
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import ConvexHull, HalfspaceIntersection, QhullError

MAX_PLANES = 2000  # far past any proxy's need; a guard against a non-terminating loop


def _bounded(normals: np.ndarray) -> bool:
    """Whether planes with these normals bound a region: the origin lies
    strictly inside their normals' hull (they span every direction)."""
    try:
        return bool((ConvexHull(normals).equations[:, 3] < -1e-9).all())
    except QhullError:  # coplanar normals: a slab or a prism, unbounded
        return False


def _vertices(planes: np.ndarray, inside: np.ndarray) -> np.ndarray | None:
    """Vertices of {x: n·x ≤ h} for rows (n, h), an interior point given; None if unbounded."""
    if not _bounded(planes[:, :3]):
        return None
    with np.errstate(divide="ignore", invalid="ignore"):  # parallel planes: dual point at infinity
        v = HalfspaceIntersection(np.hstack([planes[:, :3], -planes[:, 3:]]), inside).intersections
    return v[ConvexHull(v).vertices]


def _segment(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Closest points to p on segments ab (broadcast)."""
    ab = b - a
    t = np.clip(((p - a) * ab).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-300), 0, 1)
    return a + t[..., None] * ab


def _on_triangle(q: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Closest point to each q on its triangle abc (rows, (k, 3) each); a
    triangle of no area is its edges."""
    n = np.cross(b - a, c - a)
    size = np.linalg.norm(n, axis=-1, keepdims=True)
    n = n / np.maximum(size, 1e-300)
    f = q - ((q - a) * n).sum(-1, keepdims=True) * n  # the plane's foot
    bary = [(np.cross(v - u, f - u) * n).sum(-1) for u, v in ((a, b), (b, c), (c, a))]
    on = (bary[0] >= 0) & (bary[1] >= 0) & (bary[2] >= 0) & (size[:, 0] > 0)
    cand = np.stack([f, _segment(q, a, b), _segment(q, b, c), _segment(q, c, a)])  # (4, k, 3)
    d = ((cand - q) ** 2).sum(-1)
    d[0][~on] = np.inf
    return cand[d.argmin(0), np.arange(len(q))]


def closest(p: np.ndarray, tri: np.ndarray, planes: np.ndarray | None = None) -> np.ndarray:
    """Closest point to each of points p (m, 3) on the triangles tri (t, 3, 3),
    (m, 3). With the triangles' outward planes (t, 4: n, offset; a convex
    hull's) only those a point lies outside of are searched: from outside a
    convex polytope the closest point is on a face that faces the point."""
    near = np.ones((len(p), len(tri)), bool) if planes is None else p @ planes[:, :3].T + planes[:, 3] > -1e-9
    near[~near.any(axis=1)] = True  # inside (or on) the hull: every face
    i, j = np.nonzero(near)
    c = _on_triangle(p[i], tri[j, 0], tri[j, 1], tri[j, 2])
    d = ((c - p[i]) ** 2).sum(-1)
    order = np.lexsort((d, i))  # by point, nearest first
    first = order[np.unique(i[order], return_index=True)[1]]
    return c[first]


def outer(points: np.ndarray, pad: float, tol: float) -> np.ndarray:
    """Vertices of a convex polytope ⊇ hull(points) ⊕ ball(pad), within tol of it."""
    pts = np.asarray(points, float)
    hull = ConvexHull(pts)
    tri = pts[hull.simplices]
    keep = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) > 1e-12 * ((tri - np.roll(tri, 1, axis=1)) ** 2).sum(-1).max(
        axis=1
    )  # a sliver of no area: its edges are its neighbours'
    tri, eq = tri[keep], hull.equations[keep]
    inside = pts[hull.vertices].mean(axis=0)

    def excess(v):  # each vertex's distance past the hull grown by pad, and its outward direction
        c = closest(v, tri, eq)
        d = np.linalg.norm(v - c, axis=1)
        return d - pad, (v - c) / np.maximum(d, 1e-300)[:, None]

    c = pts.mean(axis=0)
    axes = np.linalg.svd(pts - c, full_matrices=False)[2]
    box = np.vstack([axes, -axes])
    planes = np.hstack([box, ((pts @ box.T).max(axis=0) + pad)[:, None]])
    while len(planes) < MAX_PLANES:
        v = _vertices(planes, inside)
        assert v is not None  # the box bounds it, and more planes only cut
        over, u = excess(v)
        if over.max() <= tol:
            break
        new = []
        for k in np.argsort(-over)[: np.count_nonzero(over > tol)]:  # farthest first, each
            if all(v[k] @ n[:3] <= n[3] for n in new):  # not already cut off by this round's
                new.append(np.r_[u[k], (pts @ u[k]).max() + pad])
        planes = np.vstack([planes, new])
    else:
        raise RuntimeError(f"outer: {len(planes)} planes and still beyond tol {tol}")
    for i in reversed(range(len(box))):  # the box faces, last to first
        trial = np.delete(planes, i, axis=0)
        try:
            w = _vertices(trial, inside)
        except QhullError:  # near-parallel planes qhull cannot resolve: keep the face
            continue
        if w is not None and excess(w)[0].max() <= tol:
            planes, v = trial, w
    return v
