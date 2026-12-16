"""Comparisons for kernels that deliberately mirror this Mac's Accelerate summation order.

Class (b) tests (source/float_env.py): a numba kernel against the numpy it replaced, in one process.
Where `mirrors_accelerate()` the hand-written sums are numpy's BLAS bit for bit and the assertion is
exact; elsewhere (OpenBLAS orders its sums differently) the kernel is a correct evaluation of the same
expression and the assertion is a forward-error bound, which the test states.
"""

import numpy as np

from source.float_env import mirrors_accelerate

EPS = np.finfo(float).eps


def bits(a):
    return np.asarray(a, float).view(np.int64)


def same(got, ref, bound=None, what: str = ""):
    """Exact where the kernel mirrors this BLAS; else |got - ref| <= bound (an array or scalar, > 0, the
    caller's forward-error bound for a different summation order: n·eps·Σ|terms|)."""
    if mirrors_accelerate():
        assert np.array_equal(bits(got), bits(ref)), (what, got, ref)
        return
    assert bound is not None, "give the forward-error bound for a different summation order"
    got, ref = np.asarray(got, float), np.asarray(ref, float)
    assert got.shape == ref.shape, (what, got.shape, ref.shape)
    fin = np.isfinite(ref)
    assert np.array_equal(np.isnan(got), np.isnan(ref)) and np.array_equal(
        got[~fin & ~np.isnan(ref)], ref[~fin & ~np.isnan(ref)]
    ), what
    err = np.abs(got - ref)[fin]
    assert np.all(err <= np.broadcast_to(bound, ref.shape)[fin]), (what, float(err.max()))
