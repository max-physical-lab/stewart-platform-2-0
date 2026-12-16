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
        if (
            lo[i, 0] <= hi[k, 0]
            and lo[i, 1] <= hi[k, 1]
            and lo[i, 2] <= hi[k, 2]
            and lo[k, 0] <= hi[i, 0]
            and lo[k, 1] <= hi[i, 1]
            and lo[k, 2] <= hi[i, 2]
        ):
            out[m] = n
            m += 1
    return out[:m]


def place(R, t, corners, pad) -> tuple:
    """Parts' world boxes (R parts×3×3, t parts×3; corners parts×8×3 CAD) grown by pad (parts) -> (lo, hi)."""
    w = np.einsum("pij,pcj->pci", R, corners) + t[:, None]
    lo, hi = np.empty((len(R), 3)), np.empty((len(R), 3))
    bounds(w, np.ascontiguousarray(pad, float), lo, hi)
    return lo, hi


class Grouped:
    """Pairs `among` (ascending pair indices) by the slots of their parts: CSR over slot pairs (ptr, pairs: each
    slot pair's pairs, ascending; a, b: its two slots), for boxed's first pass on the slots' boxes."""

    def __init__(self, slot, I, K, among):
        slot, among = np.asarray(slot, np.int64), np.asarray(among, np.int64)
        key = slot[I[among]] * (slot.max() + 1) + slot[K[among]]
        order = np.argsort(key, kind="stable")
        keys, starts = np.unique(key[order], return_index=True)
        self.slot, self.n = slot, int(slot.max() + 1)
        self.ptr = np.append(starts, len(among)).astype(np.int64)
        self.pairs = among[order]
        self.a, self.b = keys // self.n, keys % self.n

    @property
    def args(self) -> tuple:
        return self.slot, self.n, self.ptr, self.pairs, self.a, self.b


@njit()
def boxed(R, t, corners, grow, I, K, out, slot, ns, ptr, pairs, sa, sb) -> int:
    """Collider.candidates in one pass with the error ball's pads (space/probe.py): the pairs (Grouped.args:
    `among` by slot pair) whose world boxes, each grown by grow[part], overlap -> out[:count] (pair indices,
    ascending, as `among`). A slot pair whose slots' boxes (each the hull of its parts' boxes) do not overlap
    has no pair that does: its pairs are skipped, the rest tested part by part, the same comparisons (exact for
    finite boxes: the probe refuses a non-finite pad before it calls this; a NaN part box would drop out of its
    slot's)."""
    n = len(R)
    lo, hi = np.empty((n, 3)), np.empty((n, 3))
    slo, shi = np.full((ns, 3), math.inf), np.full((ns, 3), -math.inf)
    for p in range(n):
        for a in range(3):
            lo[p, a], hi[p, a] = math.inf, -math.inf
        for c in range(8):
            for a in range(3):
                x = (
                    R[p, a, 0] * corners[p, c, 0]
                    + R[p, a, 1] * corners[p, c, 1]
                    + R[p, a, 2] * corners[p, c, 2]
                    + t[p, a]
                )
                lo[p, a], hi[p, a] = min(lo[p, a], x), max(hi[p, a], x)
        for a in range(3):
            lo[p, a] -= grow[p]
            hi[p, a] += grow[p]
            s = slot[p]
            slo[s, a], shi[s, a] = min(slo[s, a], lo[p, a]), max(shi[s, a], hi[p, a])
    m = 0
    for g in range(len(sa)):
        u, v = sa[g], sb[g]
        if not (
            slo[u, 0] <= shi[v, 0]
            and slo[v, 0] <= shi[u, 0]
            and slo[u, 1] <= shi[v, 1]
            and slo[v, 1] <= shi[u, 1]
            and slo[u, 2] <= shi[v, 2]
            and slo[v, 2] <= shi[u, 2]
        ):
            continue
        for e in range(ptr[g], ptr[g + 1]):
            q = pairs[e]
            i, k = I[q], K[q]
            if (
                lo[i, 0] <= hi[k, 0]
                and lo[k, 0] <= hi[i, 0]
                and lo[i, 1] <= hi[k, 1]
                and lo[k, 1] <= hi[i, 1]
                and lo[i, 2] <= hi[k, 2]
                and lo[k, 2] <= hi[i, 2]
            ):
                out[m] = q
                m += 1
    out[:m].sort()
    return m
