"""The offset search's FK as one compiled loop (host/calrun/imuturn.py `fits`, host/calrun/slipsolve.py): every choice of one offset per leg of
`legs` from a grid (whole turns: multiples of TURN; a slip: any step) is solved, at each of the P observed poses, for its pose (kin/crankkernel.py
newton: CrankIK.forward from zeros, the same bits) and the rms tilt against the IMU's vertical at those poses is taken in the kernel.
Six legs, one pose, the search's 9 whole turns (9**6 choices) cost ~1.6 s here, where the same loop in Python cost ~20 s (37 µs a choice).
nogil: the host's tick is not held while it runs (the kernels of kin/crankkernel.py are nogil too)."""

import math

import numpy as np
from numba import njit

from kin import crankkernel as KK
from source.jitcache import fresh
from host.link.calmodel import TURN

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


@njit(cache=True, error_model="numpy", nogil=True)
def _misfits(qs, legs, grid, Afs, up, w, sel, center, K, out):
    """out[c]: the rms over poses of the tilt (deg) of choice c, whose digit j (base len(grid)) indexes `grid`, the offset (crank rad) added to
    the reads of legs[j] at every pose; inf where a pose does not close. qs (P, 6): the reads; Afs (P, 3): A·f per pose; w (P,): the weight each
    pose's tilt is divided by (1: the plain rms)."""
    n, base, P = legs.shape[0], grid.shape[0], qs.shape[0]
    qk = qs.copy()
    guess = np.zeros(6)
    for c in range(base**n):
        m = c
        for j in range(n):
            d = grid[m % base]
            m //= base
            for p in range(P):
                qk[p, legs[j]] = qs[p, legs[j]] + d
        acc = 0.0
        for p in range(P):
            st, x = KK.newton(qk[p], guess, 1e-10, 12, sel, center, K)
            if st != 0:
                acc = np.inf
                break
            r = KK.rpy_matrix(x[3], x[4], x[5])
            v0 = r[0] * Afs[p, 0] + r[1] * Afs[p, 1] + r[2] * Afs[p, 2]
            v1 = r[3] * Afs[p, 0] + r[4] * Afs[p, 1] + r[5] * Afs[p, 2]
            v2 = r[6] * Afs[p, 0] + r[7] * Afs[p, 1] + r[8] * Afs[p, 2]
            dot = up[0] * v0 + up[1] * v1 + up[2] * v2
            t = math.degrees(math.acos(min(max(dot, -1.0), 1.0)))
            acc += (t / w[p]) ** 2
        out[c] = np.sqrt(acc / P) if np.isfinite(acc) else np.inf


def misfits(ik, qs: np.ndarray, legs, grid: np.ndarray, Afs: np.ndarray, up: np.ndarray, w: np.ndarray | None = None) -> np.ndarray:
    """The rms tilts (deg, each pose's over its weight `w`: default 1) of all len(grid)**len(legs) choices (digit j of the index: the grid point of
    legs[j]), in `choice`'s order."""
    sel, center, K = ik.newton_args()
    out = np.empty(len(grid) ** len(legs))
    _misfits(
        np.ascontiguousarray(qs, float).reshape(-1, 6),
        np.asarray(legs, np.int64),
        np.ascontiguousarray(grid, float),
        np.ascontiguousarray(Afs, float).reshape(-1, 3),
        np.ascontiguousarray(up, float),
        np.ones(len(np.reshape(qs, (-1, 6)))) if w is None else np.ascontiguousarray(w, float),
        sel,
        center,
        K,
        out,
    )
    return out


def tilts(ik, q: np.ndarray, legs, span: int, Af: np.ndarray, up: np.ndarray) -> np.ndarray:
    """The tilts (deg) of all (2·span+1)**len(legs) whole-turn choices at one pose, in the order `choice` decodes; inf where a choice's pose does not close."""
    return misfits(ik, q, legs, np.arange(-span, span + 1) * TURN, Af, up)


def choice(c: int, n: int, span: int) -> tuple[int, ...]:
    """The whole turns of each of the `n` legs (in `legs` order) for choice index `c` of `tilts`."""
    base = 2 * span + 1
    return tuple(((c // base**j) % base) - span for j in range(n))
