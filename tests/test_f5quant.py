"""balance/f5slots.py quant: an F5 target as the frame carries it (docs/hardware/g474-delivery.md §4.3, B9).
Off (KF F5Q 0): as is. Rounded: whole absAxis counts, within half a count. Shaped: the residual carried, so
the targets' running sum keeps within half a count of the trajectory's (first-order noise shaping), per drive."""

import math

import numpy as np

from balance import f5slots as S

Q = S.ABS_AXIS / (2 * math.pi)  # counts per motor rad


def _arrays(q: float, shape: bool):
    DF, KF = np.zeros((2, S.NDF)), np.zeros(S.NKF)
    KF[S.F5Q], KF[S.F5SHAPE] = q, float(shape)
    return DF, KF


def test_off_rounded_and_shaped():
    rng = np.random.default_rng(3)
    x = np.cumsum(rng.normal(0.0, 3e-4, 4000)) + 12.3  # motor rad: a slow drift, under a count a frame at times
    DF, KF = _arrays(0.0, False)
    assert [S.quant(DF, KF, 0, v) for v in x] == list(x)
    DF, KF = _arrays(Q, False)
    r = np.array([S.quant(DF, KF, 0, v) for v in x])
    assert np.allclose(r * Q, np.round(r * Q), atol=1e-6) and np.abs(r - x).max() <= 0.5 / Q + 1e-12
    assert not DF[:, S.F5RES].any()  # plain rounding keeps no residual
    DF, KF = _arrays(Q, True)
    s = np.array([S.quant(DF, KF, 1, v) for v in x])
    assert np.allclose(s * Q, np.round(s * Q), atol=1e-6)
    assert np.abs(np.cumsum(s - x)).max() * Q <= 0.5 + 1e-6  # the error's running sum bounded: noise shaped
    assert DF[0, S.F5RES] == 0 and abs(DF[1, S.F5RES]) <= 0.5  # drive 1's own residual
