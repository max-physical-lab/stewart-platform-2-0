"""An extrusion as convex prisms: the contact proxy of a non-convex plate.

The convex hull of a plate with notches and a central opening (the frame's
top plate), or of a wall bent into an L, would fill them, where the legs
pass. Instead the extrusion's axis is found (the principal axis whose two
end planes hold every vertex: a plate's thickness, a wall's height), its
cap there (the triangles lying in the far plane) is merged into convex
polygons, Hertel–Mehlhorn: two polygons sharing an edge become one whenever
their union is convex, longest edges first, or their convex hull where it
reaches at most SAG past the plate's outline (a concave arc, whose every
vertex is reflex, would stay one piece per facet); each is then extruded
along the axis. Exact up to SAG for an extrusion; `prisms` refuses a part
that is not one (a step, a chamfer): it needs another rule.
Units: mm.
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import ConvexHull

TOL = 1e-3  # mm: vertices on the face, and containment
SAG = 0.3  # mm a merged piece may reach past the plate's outline (filling a concave arc)


def _cross(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def _convex(loop: list, p: np.ndarray) -> bool:
    q = p[loop]
    e = np.roll(q, -1, 0) - q
    f = np.roll(e, -1, 0)
    return bool((e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0] >= -1e-9).all())


def _merge(a: list, b: list, i: int, j: int) -> list:
    """a has the edge i→j, b has j→i: their union's loop."""
    ra = a[a.index(j) :] + a[: a.index(j)]  # j … i
    rb = b[b.index(i) :] + b[: b.index(i)]  # i … j
    return ra + rb[1:-1]


def _bulge(hull: list, outline, p: np.ndarray) -> float:
    """How far the hull (CCW loop) reaches past the plate: the deepest
    vertex of the plate's whole outline inside it (its own reflex corners,
    or another part of the outline it swallows: a notch, a hole), from its
    boundary. An upper bound where it swallows a hole whole."""
    q = p[hull]
    a, b = q, np.roll(q, -1, 0)
    on = set(hull)
    x = p[[v for v in outline if v not in on]]
    if not len(x):
        return 0.0
    e = b - a
    left = e[None, :, 0] * (x[:, None, 1] - a[None, :, 1]) - e[None, :, 1] * (x[:, None, 0] - a[None, :, 0])
    x = x[(left > 1e-9).all(1)][:, None, :]  # strictly inside
    if not len(x):
        return 0.0
    t = np.clip(((x - a) * e).sum(-1) / (e**2).sum(-1), 0, 1)
    return float(np.linalg.norm(x - (a + t[..., None] * e), axis=-1).min(1).max())


def polygons(p: np.ndarray, tris, sag: float = 0.0) -> list[list]:
    """Convex CCW loops (indices into p, 2D) covering the triangles; two
    become their hull where it bulges at most `sag` past the outline."""
    polys, cover = {}, {}
    for k, t in enumerate(tris):
        a, b, c = (p[i] for i in t)
        polys[k] = list(t) if _cross(b - a, c - a) > 0 else [t[0], t[2], t[1]]
        cover[k] = set(t)
    owner = {}
    for k, loop in polys.items():
        for i, j in zip(loop, loop[1:] + loop[:1], strict=True):
            owner[(i, j)] = k
    edges = {(min(i, j), max(i, j)) for i, j in owner}
    border = {v for i, j in owner if (j, i) not in owner for v in (i, j)}  # the outline's vertices
    for u, v in sorted(
        (e for e in edges if (e[1], e[0]) in owner and e in owner),
        key=lambda e: -float(np.linalg.norm(p[e[0]] - p[e[1]])),
    ):
        for i, j in ((u, v), (v, u)):
            ka, kb = owner.get((i, j)), owner.get((j, i))
            if ka is None or kb is None or ka == kb:
                continue
            loop = _merge(polys[ka], polys[kb], i, j)
            covered = cover[ka] | cover[kb]
            if not _convex(loop, p):
                pts = sorted(covered)
                loop = [pts[h] for h in ConvexHull(p[pts]).vertices]
                if _bulge(loop, border, p) > sag:
                    continue
            for x, y in list(owner):
                if owner[(x, y)] in (ka, kb):
                    del owner[(x, y)]
            del polys[kb], cover[kb]
            polys[ka], cover[ka] = loop, covered
            for x, y in zip(loop, loop[1:] + loop[:1], strict=True):
                owner[(x, y)] = ka
            break
    return [_simplify(loop, p) for loop in polys.values()]


def _simplify(loop: list, p: np.ndarray) -> list:
    """Drop collinear vertices (their hull needs only the corners)."""
    keep = []
    for k, i in enumerate(loop):
        a, b = p[loop[k - 1]], p[loop[(k + 1) % len(loop)]]
        if abs(_cross(p[i] - a, b - a)) > 1e-9 * max(1.0, np.linalg.norm(b - a) ** 2):
            keep.append(i)
    return keep


def prisms(V: np.ndarray, F: np.ndarray) -> list[np.ndarray]:
    """Convex prisms (each its corner vertices, (k, 3)) whose union is the extrusion."""
    c = V.mean(0)
    axes = np.linalg.svd(V - c, full_matrices=False)[2]
    on = [((np.abs(h - h.min()) < TOL) | (np.abs(h - h.max()) < TOL)).mean() for h in axes @ (V - c).T]
    k = int(np.argmax(on))
    if on[k] < 1:
        raise ValueError(f"not an extrusion: at best {on[k]:.0%} of the vertices on two end planes")
    axis, plane = axes[k], np.delete(axes, k, 0)
    h = (V - c) @ axis
    lo, hi = h.min(), h.max()
    top = [t for t in F if (np.abs(h[t] - hi) < TOL).all()]
    uv = (V - c) @ plane.T
    key = {}
    idx = np.array([key.setdefault(tuple(np.round(q, 6)), len(key)) for q in uv])
    pts = np.array(list(key)) if key else np.zeros((0, 2))
    tris = [tuple(idx[t]) for t in top if len(set(idx[t])) == 3]
    out = []
    for loop in polygons(pts, tris, SAG):
        ring = c + pts[loop] @ plane
        out.append(np.vstack([ring + lo * axis, ring + hi * axis]))
    inside = np.zeros(len(V), bool)
    for prism in out:
        q = (prism - c) @ plane.T
        loop = q[: len(q) // 2]
        e = np.roll(loop, -1, 0) - loop
        rel = uv[:, None, :] - loop[None]
        inside |= (e[None, :, 0] * rel[..., 1] - e[None, :, 1] * rel[..., 0] >= -TOL * np.linalg.norm(e, axis=1)).all(1)
    if not inside.all():
        raise ValueError(f"{(~inside).sum()} of the part's vertices lie outside its cap's prisms")
    return out
