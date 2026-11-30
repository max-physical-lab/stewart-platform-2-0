"""A closed mesh cut into slabs along an axis, each slab's convex hull
containing the part within it: the pieces of a contact proxy
(twin/proxies.py) where one hull would fill a gap a neighbour passes
through. Units: the points' (mm in twin/proxies.py).
"""

from __future__ import annotations

from itertools import pairwise

import numpy as np


def split(pts: np.ndarray, faces: np.ndarray, k: int) -> list[np.ndarray]:
    """A closed mesh as k slabs of equal length along its long (principal) axis (`slabs`)."""
    ax = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)[2][0]
    t = pts @ ax
    return slabs(pts, faces, ax, np.linspace(t.min(), t.max(), k + 1)[1:-1])


STEP_COS = 0.9999  # a face normal to the axis: within 0.8°
STEP_GAP = 0.05  # mm: faces this close are one step (and a step this close to an end is the end)
STEP_OFF = 1e-3  # mm: a cut's offset from its step's face, onto the empty side


def steps(pts: np.ndarray, faces: np.ndarray, w) -> list[np.ndarray]:
    """A closed mesh cut at its steps along w: its planar faces normal to w,
    between its ends, grouped by level (within STEP_GAP); each cut lies
    STEP_OFF off its face on the empty side (the side its outward normal
    points to), so the face and the wall below it go with the slab they
    bound and the slab past it does not refill the step's corner. On the
    face itself the cut would be the face's float noise: the slab past it
    took the face's rim whenever the cut fell on the material's side
    (`slabs`)."""
    w = np.asarray(w, float) / np.linalg.norm(w)
    tri = pts[faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    a = np.linalg.norm(n, axis=1)
    level, up = tri.mean(axis=1) @ w, n @ w  # up: area-weighted outward normal along w
    t = pts @ w
    k = (a > 0) & (np.abs(up) > STEP_COS * a) & (level > t.min() + STEP_GAP) & (level < t.max() - STEP_GAP)
    order = np.argsort(level[k])
    level, up, a = level[k][order], up[k][order], a[k][order]
    groups = np.split(np.arange(len(level)), np.flatnonzero(np.diff(level) > STEP_GAP) + 1) if len(level) else []
    inner = [np.average(level[g], weights=a[g]) + STEP_OFF * np.sign(up[g].sum()) for g in groups]
    return slabs(pts, faces, w, sorted(inner))


def slabs(pts: np.ndarray, faces: np.ndarray, ax, inner) -> list[np.ndarray]:
    """A closed mesh as point sets, slabs along ax between its ends and the
    planes at `inner` (ascending), each slab's hull containing the part
    within it: its edges clipped to the slab's open interval, and an edge
    normal to ax (all of it at one level) whole, in the slab if its level is
    inside it or on an inner cut plane it bounds, so a face lying exactly on
    a cut plane is kept (in both slabs it bounds: conservative; an open
    interval would drop it). On the ends the interval stays open: a face
    there is the walls' rim, and its interior points would only move the
    fit's principal box (twin/outer.py)."""
    t = pts @ ax
    cuts = [t.min(), *inner, t.max()]
    e = np.unique(np.sort(np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1), axis=0)
    e = np.where((t[e[:, 0]] <= t[e[:, 1]])[:, None], e, e[:, ::-1])  # ta <= tb
    ta, tb, A, B = t[e[:, 0]], t[e[:, 1]], pts[e[:, 0]], pts[e[:, 1]]
    flat, span = tb == ta, np.where(tb > ta, tb - ta, 1.0)
    out = []
    for k, (lo, hi) in enumerate(pairwise(cuts)):
        on_lo, on_hi = k > 0, k < len(inner)  # the plane is an inner cut, not an end
        m = np.where(flat, (ta >= lo if on_lo else ta > lo) & (ta <= hi if on_hi else ta < hi), (ta < hi) & (tb > lo))
        s0 = np.where(flat[m], 0.0, np.clip((lo - ta[m]) / span[m], 0, 1))[:, None]
        s1 = np.where(flat[m], 1.0, np.clip((hi - ta[m]) / span[m], 0, 1))[:, None]
        d = B[m] - A[m]
        out.append(np.vstack([A[m] + s0 * d, A[m] + s1 * d]))
    return out
