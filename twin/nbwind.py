"""The inside test of twin/fat.py as a compiled kernel: the generalized winding number of a closed triangle mesh at each query point.

The winding number sums each triangle's signed solid angle seen from the point (Van Oosterom & Strackee, 1983: tan(Ω/2) =
a·(b×c) / (|a||b||c| + (a·b)|c| + (a·c)|b| + (b·c)|a|), a, b, c the corners relative to the point) over 4π: ±1 inside a closed
mesh, 0 outside, whatever the orientation (the sign is the faces' winding). It replaces trimesh's ray test (`Trimesh.contains`,
rtree-backed), which took ~1 s a call and 83 % of a twin build (3037 calls, 2971 s of 3769 s, cProfile on felix 2026-12-04).
"""

from __future__ import annotations

import math

import numpy as np
from numba import njit, prange

from source.jitcache import fresh

fresh(__file__)


@njit(cache=True, parallel=True)
def winding(V: np.ndarray, F: np.ndarray, P: np.ndarray) -> np.ndarray:
    """The winding number of the mesh (V, F) at each row of P."""
    out = np.empty(P.shape[0])
    for q in prange(P.shape[0]):
        px, py, pz = P[q, 0], P[q, 1], P[q, 2]
        s = 0.0
        for t in range(F.shape[0]):
            i, j, k = F[t, 0], F[t, 1], F[t, 2]
            ax, ay, az = V[i, 0] - px, V[i, 1] - py, V[i, 2] - pz
            bx, by, bz = V[j, 0] - px, V[j, 1] - py, V[j, 2] - pz
            cx, cy, cz = V[k, 0] - px, V[k, 1] - py, V[k, 2] - pz
            la = math.sqrt(ax * ax + ay * ay + az * az)
            lb = math.sqrt(bx * bx + by * by + bz * bz)
            lc = math.sqrt(cx * cx + cy * cy + cz * cz)
            det = ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
            div = (
                la * lb * lc
                + (ax * bx + ay * by + az * bz) * lc
                + (ax * cx + ay * cy + az * cz) * lb
                + (bx * cx + by * cy + bz * cz) * la
            )
            s += 2.0 * math.atan2(det, div)
        out[q] = s / (4.0 * math.pi)
    return out


def inside(V: np.ndarray, F: np.ndarray, P: np.ndarray) -> np.ndarray:
    """Whether each point of P lies inside the closed mesh (V, F): |winding| > 1/2."""
    w = winding(np.ascontiguousarray(V, float), np.ascontiguousarray(F, np.int64), np.ascontiguousarray(P, float))
    return np.abs(w) > 0.5
