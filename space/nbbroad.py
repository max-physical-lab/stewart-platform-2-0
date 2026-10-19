"""The collider's broad phase (space/collide.py boxes, candidates): the pairs
whose part boxes, placed in the world and grown by a pad, overlap. The
corners are placed by numpy's einsum as before (its summation order, which
varies with alignment, is the boxes' bits); the bounds and the overlap test
are compiled. The numpy test built ~25,800 pairs × 3 axes of fancy-indexed
temporaries per call (2 ms, half a design walk's probe); the same
comparisons here, so the same boxes and the same pairs
(tests/test_space_broad.py)."""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from .ik import njit

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


@njit()
def bounds(w, pad, lo, hi):
    """Placed corners w parts×8×3, pad parts -> lo, hi parts×3 (filled): the grown boxes."""
    for p in range(w.shape[0]):
        for i in range(3):
            mn, mx = math.inf, -math.inf
            for c in range(w.shape[1]):
                mn, mx = min(mn, w[p, c, i]), max(mx, w[p, c, i])
            lo[p, i], hi[p, i] = mn - pad[p], mx + pad[p]


@njit()
def overlapping(I, K, among, lo, hi):
    """The pairs of `among` (indices into I, K) whose boxes overlap -> their indices, in order."""
    out, m = np.empty(len(among), np.int64), 0
    for n in among:
        i, k = I[n], K[n]
        if (lo[i, 0] <= hi[k, 0] and lo[i, 1] <= hi[k, 1] and lo[i, 2] <= hi[k, 2]
                and lo[k, 0] <= hi[i, 0] and lo[k, 1] <= hi[i, 1] and lo[k, 2] <= hi[i, 2]):
            out[m] = n
            m += 1
    return out[:m]


def place(R, t, corners, pad) -> tuple:
    """Parts' world boxes (R parts×3×3, t parts×3; corners parts×8×3 CAD) grown by pad (parts) -> (lo, hi)."""
    w = np.einsum("pij,pcj->pci", R, corners) + t[:, None]
    lo, hi = np.empty((len(R), 3)), np.empty((len(R), 3))
    bounds(w, np.ascontiguousarray(pad, float), lo, hi)
    return lo, hi
