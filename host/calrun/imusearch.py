"""The whole-turn search's FK as one compiled loop (host/calrun/imuturn.py `fits`): every choice of whole turns on `legs` in [−span, span] is
solved for its pose (kin/crankkernel.py newton: CrankIK.forward from zeros, the same bits) and its tilt against the IMU's vertical is taken
in the kernel. Six legs at the search's span (9**6 choices) cost ~1.6 s here, where the same loop in Python cost ~20 s (37 µs a choice).
nogil: the host's tick is not held while it runs (the kernels of kin/crankkernel.py are nogil too)."""

import math

import numpy as np
from numba import njit

from kin import crankkernel as KK
from source.jitcache import fresh
from host.link.calmodel import TURN

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


@njit(cache=True, error_model="numpy", nogil=True)
def _tilts(q, legs, span, Af, up, sel, center, K, out):
    """out[c]: the tilt (deg) of choice c, whose digit j (base 2·span+1) is the whole turns of legs[j] less span; inf where no pose closes.
    Af = A·f (the IMU's gravity in the frame of the FK's vertical), up = the base level (imucal.Cal.up): tilt = arccos(up·(R·Af))."""
    n = legs.shape[0]
    base = 2 * span + 1
    qk = q.copy()
    guess = np.zeros(6)
    for c in range(base**n):
        m = c
        for j in range(n):
            qk[legs[j]] = q[legs[j]] + ((m % base) - span) * TURN
            m //= base
        st, x = KK.newton(qk, guess, 1e-10, 12, sel, center, K)
        if st != 0:
            out[c] = np.inf
            continue
        r = KK.rpy_matrix(x[3], x[4], x[5])
        v0 = r[0] * Af[0] + r[1] * Af[1] + r[2] * Af[2]
        v1 = r[3] * Af[0] + r[4] * Af[1] + r[5] * Af[2]
        v2 = r[6] * Af[0] + r[7] * Af[1] + r[8] * Af[2]
        dot = up[0] * v0 + up[1] * v1 + up[2] * v2
        out[c] = math.degrees(math.acos(min(max(dot, -1.0), 1.0)))


def tilts(ik, q, legs, span: int, Af: np.ndarray, up: np.ndarray) -> np.ndarray:
    """The tilts (deg) of all (2·span+1)**len(legs) choices, in the order `choice` decodes; inf where a choice's pose does not close."""
    sel, center, K = ik.newton_args()
    out = np.empty((2 * span + 1) ** len(legs))
    _tilts(
        np.ascontiguousarray(q, float),
        np.asarray(legs, np.int64),
        span,
        np.ascontiguousarray(Af, float),
        np.ascontiguousarray(up, float),
        sel,
        center,
        K,
        out,
    )
    return out


def choice(c: int, n: int, span: int) -> tuple[int, ...]:
    """The whole turns of each of the `n` legs (in `legs` order) for choice index `c` of `tilts`."""
    base = 2 * span + 1
    return tuple(((c // base**j) % base) - span for j in range(n))
