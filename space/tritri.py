"""Triangle–triangle intersection segments, vectorized (the contact rule of
web/collide/engine.js, three-mesh-bvh's ExtendedTriangle.intersectsTriangle):
two triangles penetrate where each crosses the other's plane and the two
crossings overlap along the planes' common line; that overlap is the
contact segment. Coplanar triangles and a single shared point are touching,
not penetrating (a segment shorter than TOUCH counts as none).
"""

from __future__ import annotations

import numpy as np

TOUCH = 1e-6  # mm: a shorter contact segment is a touch
COPLANAR = 1 - 1e-10  # |n1·n2| above this: coplanar
ON = 1e-10  # mm: a vertex this close to the other plane lies on it


def _normal(T):
    """Unit normals; nan for a zero-area facet (it then meets nothing: three-mesh-bvh
    reports a spurious contact for one, a deliberate difference)."""
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    with np.errstate(invalid="ignore", divide="ignore"):
        return n / np.linalg.norm(n, axis=1, keepdims=True)


def _crossing(T, n, p, L):
    """Where triangles T (n×3×3) meet planes (normal n, point p): the
    interval [lo, hi] of the crossing points along L, and whether any."""
    d = np.einsum("nij,nj->ni", T - p[:, None], n)
    d = np.where(np.abs(d) <= ON, 0.0, d)
    s = np.einsum("nij,nj->ni", T, L)  # vertex positions along L
    lo, hi = np.full(len(T), np.inf), np.full(len(T), -np.inf)
    for i, j in ((0, 1), (1, 2), (2, 0)):
        on = d[:, i] == 0
        lo, hi = np.where(on, np.minimum(lo, s[:, i]), lo), np.where(on, np.maximum(hi, s[:, i]), hi)
        cross = d[:, i] * d[:, j] < 0
        u = np.where(cross, d[:, i] / np.where(cross, d[:, i] - d[:, j], 1), 0)
        x = s[:, i] + u * (s[:, j] - s[:, i])
        lo, hi = np.where(cross, np.minimum(lo, x), lo), np.where(cross, np.maximum(hi, x), hi)
    return lo, hi, hi >= lo


def segments(A, B):
    """Triangles A, B (n×3×3, one frame) -> (start n×3, end n×3, hit n):
    hit where they penetrate (a segment of at least TOUCH)."""
    if len(A) == 0:
        z = np.zeros((0, 3))
        return z, z, np.zeros(0, bool)
    nA, nB = _normal(A), _normal(B)
    L = np.cross(nA, nB)
    ok = np.abs(np.einsum("ni,ni->n", nA, nB)) <= COPLANAR  # nan (a zero-area facet): False
    L = L / np.where(ok, np.linalg.norm(L, axis=1), 1)[:, None]
    nA, nB, L = (np.where(ok[:, None], x, 0.0) for x in (nA, nB, L))
    lo1, hi1, any1 = _crossing(A, nB, B[:, 0], L)
    lo2, hi2, any2 = _crossing(B, nA, A[:, 0], L)
    lo, hi = np.maximum(lo1, lo2), np.minimum(hi1, hi2)
    hit = ok & any1 & any2 & (hi - lo >= TOUCH)
    # a point of the common line: where it meets the plane through A's centroid ⟂ L
    c = A.mean(1)
    M = np.stack([nA, nB, L], 1)
    rhs = np.stack([np.einsum("ni,ni->n", nA, A[:, 0]), np.einsum("ni,ni->n", nB, B[:, 0]),
                    np.einsum("ni,ni->n", L, c)], 1)
    x0 = np.zeros_like(c)
    x0[ok] = np.linalg.solve(M[ok], rhs[ok][..., None])[..., 0]
    s0 = np.einsum("ni,ni->n", x0, L)
    lo, hi = np.where(hit, lo, s0), np.where(hit, hi, s0)
    return x0 + (lo - s0)[:, None] * L, x0 + (hi - s0)[:, None] * L, hit
