"""kin/crank.py's crank solve and its forward Newton as compiled kernels (numba).

Pure performance: the numpy arithmetic of CrankIK.candidates and
CrankIK._newton, operation by operation and in its order, bit for bit
(tests/test_crankkernel.py against the numpy originals). One crank solve was
~25 small numpy operations (24 µs) and a forward 3–10 of them plus a
solve each; here a solve is ~1 µs.

Bit for bit means reproducing what numpy's own kernels do with the same
operands on this machine, none of it written in the Python source:
- `R @ center` (3×3 · 3): numpy's plain loop, (p0 + p1) + p2, each product rounded;
- `upper @ R.T` (6×3 · 3×3, BLAS dgemm): a fused multiply-add chain along k,
  fma(a2, b2, fma(a1, b1, a0·b0));
- `einsum("ij,ij->i")` over 3 columns (two lanes, the tail masked):
  fma(a2, b2, a0·b0) + a1·b1;
- sin, cos, arctan2, arccos, hypot, sqrt: the libm ones numba calls too;
- `np.linalg.solve` on 6×6: LAPACK dgesv, the one numba's own solve calls.
Nothing else is fused (LLVM fuses only what carries a contract flag, and no
kernel here sets one: no fastmath), and float division is numpy's
(inf/nan, not raising: error_model "numpy").

If numpy or its BLAS changes how it sums, tests/test_crankkernel.py turns red.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
from llvmlite import ir
from numba import njit as _njit
from numba import types
from numba.extending import intrinsic

from source.jitcache import fresh
from core.angle import DEG

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

FD_STEP = 1e-3  # kin/crank.py FK_STEP: the Jacobian's central difference


def njit(*sig):
    """Compiled (or read from the cache) at import, not at a first call inside the host's tick."""
    return _njit(list(sig), cache=True, error_model="numpy", nogil=True)


@intrinsic
def _fma_intrinsic(typingctx, a, b, c):
    def codegen(context, builder, signature, args):
        f64 = ir.DoubleType()
        llvm_fma = builder.module.declare_intrinsic("llvm.fma", [f64], ir.FunctionType(f64, [f64, f64, f64]))
        return builder.call(llvm_fma, args)

    return types.float64(types.float64, types.float64, types.float64), codegen


# a·b + c rounded once (llvm.fma: the fmadd BLAS's dgemm and numpy's einsum issue); numba drops the typingctx argument
fma: Callable[[float, float, float], float] = _fma_intrinsic  # pyright: ignore[reportAssignmentType]  # numba's intrinsic takes a typingctx argument this Callable type leaves out


# inputs are read-only types: a read-only array (a frozen constant) is accepted as numpy accepted it
F = "float64"
FV, FM, IV = "Array(float64, 1, 'C', readonly=True)", "Array(float64, 2, 'C', readonly=True)", "Array(int64, 1, 'C', readonly=True)"


@_njit(cache=True, error_model="numpy", inline="always")
def _sincos(x):
    """(sin x, cos x) as two libm calls, as numpy's two ufuncs. LLVM turns sin(x) and cos(x) of one value into
    Darwin's __sincos_stret, whose sin is 1 ulp off on 0.3 % of the arguments (and the crank angles with it);
    x + 0.0 is x to everything but LLVM (a zero's sign: cos is even), so the calls stay apart
    (tests/test_crankkernel.py: no sincos in the assembly)."""
    return math.sin(x), math.cos(x + 0.0)


@_njit(cache=True, error_model="numpy", inline="always")
def _wrap(x):
    s, c = _sincos(x)
    return math.atan2(s, c)


@_njit(cache=True, error_model="numpy", nogil=True)
def rpy_matrix(roll, pitch, yaw):
    """R = Rz(yaw)·Ry(pitch)·Rx(roll) (deg in) as its nine entries, row-major: the one forward of the pose convention
    (kin/crank.py pose_rotation, space/ikpose.py pose_T, control/ctlkernel.py tilt_pose). A tuple: no array per call."""
    sr, cr = _sincos(roll * DEG)
    sp, cp = _sincos(pitch * DEG)
    sy, cy = _sincos(yaw * DEG)
    return (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr, sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr, -sp, cp * sr, cp * cr)


@_njit(cache=True, error_model="numpy", nogil=True)
def euler_rpy(R):
    """The inverse of rpy_matrix: (roll, pitch, yaw) deg of R (3×3) = Rz·Ry·Rx, the one inverse (kin/crank.py euler_of and
    space/ikpose.py's extremes call it). The pitch's asin takes np.clip's bounds, so a NaN stays NaN."""
    s = -R[2, 0]
    s = -1.0 if s < -1.0 else (1.0 if s > 1.0 else s)
    return math.atan2(R[2, 1], R[2, 2]) / DEG, math.asin(s) / DEG, math.atan2(R[1, 0], R[0, 0]) / DEG


@_njit(cache=True, error_model="numpy", nogil=True)
def fill_candidates(pose, center, K, cand, ok):
    """CrankIK.candidates into cand (2, legs) and ok (legs). K: per leg upper(3), pivot(3), e1(3), e2(3), c, rod."""
    r00, r01, r02, r10, r11, r12, r20, r21, r22 = rpy_matrix(pose[3], pose[4], pose[5])
    t0 = (center[0] - ((r00 * center[0] + r01 * center[1]) + r02 * center[2])) + pose[0]
    t1 = (center[1] - ((r10 * center[0] + r11 * center[1]) + r12 * center[2])) + pose[1]
    t2 = (center[2] - ((r20 * center[0] + r21 * center[1]) + r22 * center[2])) + pose[2]
    for i in range(K.shape[0]):
        k = K[i]
        w0, w1, w2 = k[0], k[1], k[2]
        u0 = (fma(w2, r02, fma(w1, r01, w0 * r00)) + t0) - k[3]  # mount i at Tp·M_i: its upper center
        u1 = (fma(w2, r12, fma(w1, r11, w0 * r10)) + t1) - k[4]
        u2 = (fma(w2, r22, fma(w1, r21, w0 * r20)) + t2) - k[5]
        a = fma(u2, k[8], u0 * k[6]) + u1 * k[7]
        b = fma(u2, k[11], u0 * k[9]) + u1 * k[10]
        h = math.hypot(a, b)
        c, rod = k[12], k[13]
        kk = ((fma(u2, u2, u0 * u0) + u1 * u1 + c * c) - rod * rod) / (2 * c)
        ok[i] = abs(kk) <= h
        v = kk / h
        v = -1.0 if v < -1.0 else (1.0 if v > 1.0 else v)  # np.clip (nan stays nan)
        base, d = math.atan2(b, a), math.acos(v)
        cand[0, i] = _wrap(base - d)
        cand[1, i] = _wrap(base + d)


@njit(f"{FV}, {FV}, {FM}")
def candidates(pose, center, K):
    """(2, legs) crank angles [base − d, base + d] and ok per leg."""
    cand, ok = np.empty((2, K.shape[0])), np.empty(K.shape[0], np.bool_)
    fill_candidates(pose, center, K, cand, ok)
    return cand, ok


@njit(f"{FV}, {FV}, {FM}, {IV}, {FV}")
def reach(pose, center, K, sel, keep):
    """CrankIK.reach: leg i on branch sel[i]; a leg that cannot close keeps keep[i]."""
    cand, ok = candidates(pose, center, K)
    q = np.empty(K.shape[0])
    for i in range(K.shape[0]):
        q[i] = cand[sel[i], i] if ok[i] else keep[i]
    return q, ok


@_njit(cache=True, error_model="numpy", nogil=True)
def _err(x, q, center, K, sel, cand, ok, err):
    """err = wrap(q − solve(x)) into err (an encoder past ±π: the same crank angle) and its largest |·|;
    False if a leg cannot close."""
    fill_candidates(x, center, K, cand, ok)
    e = 0.0
    for i in range(K.shape[0]):
        if not ok[i]:
            return False, 0.0
        err[i] = _wrap(q[i] - cand[sel[i], i])
        v = abs(err[i])
        e = v if (v > e or v != v) else e  # np.max: nan wins
    return True, e


@_njit(cache=True, error_model="numpy", nogil=True)
def _closes(pose, center, K, sel, cand, ok, out):
    """out = the crank angles of pose on the branches sel; False if a leg cannot close (CrankIK.solve raising)."""
    fill_candidates(pose, center, K, cand, ok)
    for i in range(K.shape[0]):
        if not ok[i]:
            return False
        out[i] = cand[sel[i], i]
    return True


@njit(f"{FV}, {FV}, {F}, int64, {FM}, boolean, {IV}, {FV}, {FM}")
def newton(q, guess, tol, iters, J, chord, sel, center, K):
    """CrankIK._newton: chord iterations on J, or Newton (a Jacobian each iteration) if not chord.
    -> (status, x, Jlast, Jdone, fail): status 0 converged, 1 stalled or left the workspace (None), 2 a Jacobian
    pose is out of reach (fail: that pose; the error is the caller's); Jlast the last complete Jacobian if Jdone."""
    n = K.shape[0]
    x, last = guess.copy(), np.inf
    cand, ok, err = np.empty((2, n)), np.empty(n, np.bool_), np.empty(n)
    xp, xm, qp, qm = np.empty(6), np.empty(6), np.empty(n), np.empty(n)
    Jx, Jlast, jdone = np.empty((n, 6)), np.empty((n, 6)), False
    for _ in range(iters):
        good, e = _err(x, q, center, K, sel, cand, ok, err)
        if not good:
            return 1, x, Jlast, jdone, xp  # an iterate left the workspace
        if e < tol:
            return 0, x, Jlast, jdone, xp
        if chord and e > 0.5 * last:
            return 1, x, Jlast, jdone, xp
        last = e
        if not chord:
            for k in range(6):  # CrankIK.jacobian: central differences of the solve
                for j in range(6):
                    dx = FD_STEP if j == k else 0.0
                    xp[j], xm[j] = x[j] + dx, x[j] - dx
                if not _closes(xp, center, K, sel, cand, ok, qp):
                    return 2, x, Jlast, jdone, xp
                if not _closes(xm, center, K, sel, cand, ok, qm):
                    return 2, x, Jlast, jdone, xm
                for i in range(n):
                    Jx[i, k] = (qp[i] - qm[i]) / (2 * FD_STEP)
            Jlast[:, :] = Jx
            jdone = True
        d = np.linalg.solve(J if chord else Jx, err)
        for i in range(6):
            x[i] = x[i] + d[i]
    return 1, x, Jlast, jdone, xp
