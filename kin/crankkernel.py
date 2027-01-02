"""kin/crank.py's crank solve and its forward Newton as compiled kernels (numba).

Pure performance: the numpy arithmetic of CrankIK.candidates and the
crank solve, operation by operation and in its order, bit for bit. The Jacobian (fill_jacobian) and the Newton
built on it are the analytic formulas, not numpy's original central differences: they agree with those within
the Jacobian's own rounding (tests/test_crankkernel.py)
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
FV, FM, IV = (
    "Array(float64, 1, 'C', readonly=True)",
    "Array(float64, 2, 'C', readonly=True)",
    "Array(int64, 1, 'C', readonly=True)",
)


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
    return (
        cy * cp,
        cy * sp * sr - sy * cr,
        cy * sp * cr + sy * sr,
        sy * cp,
        sy * sp * sr + cy * cr,
        sy * sp * cr - cy * sr,
        -sp,
        cp * sr,
        cp * cr,
    )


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


@njit(f"{FV}, {FV}, {FV}, {FV}, {FM}, {FM}")
def load(q, pose, center, down, K, w):
    """kin/lash.py `load` at the crank angles q, in numpy's order of operations (the emulator asks thousands of times a
    plant second). K: as `candidates` takes it, w: each crank's axis (legs, 3). LinAlgError at a singular pose."""
    R = rpy_matrix(pose[3], pose[4], pose[5])
    n_legs = K.shape[0]
    n, arm, A = np.empty((n_legs, 3)), np.empty((n_legs, 3)), np.empty((6, n_legs))
    u, o = np.empty(3), np.empty(3)
    for j in range(3):
        o[j] = center[j] + pose[j]
    for i in range(n_legs):
        k = K[i]
        d0, d1, d2 = k[0] - center[0], k[1] - center[1], k[2] - center[2]
        s, c = _sincos(q[i])
        for j in range(3):
            u[j] = fma(d2, R[3 * j + 2], fma(d1, R[3 * j + 1], d0 * R[3 * j])) + o[j]
            arm[i, j] = k[12] * (c * k[6 + j] + s * k[9 + j])
            n[i, j] = u[j] - k[3 + j] - arm[i, j]
        norm = math.sqrt(n[i, 0] * n[i, 0] + n[i, 1] * n[i, 1] + n[i, 2] * n[i, 2])
        for j in range(3):
            n[i, j] /= norm
        a0, a1, a2 = u[0] - o[0], u[1] - o[1], u[2] - o[2]
        A[0, i], A[1, i], A[2, i] = n[i, 0], n[i, 1], n[i, 2]
        A[3, i] = a1 * n[i, 2] - a2 * n[i, 1]
        A[4, i] = a2 * n[i, 0] - a0 * n[i, 2]
        A[5, i] = a0 * n[i, 1] - a1 * n[i, 0]
    out = np.linalg.solve(A, down.copy())
    for i in range(n_legs):
        c0 = w[i, 1] * arm[i, 2] - w[i, 2] * arm[i, 1]
        c1 = w[i, 2] * arm[i, 0] - w[i, 0] * arm[i, 2]
        c2 = w[i, 0] * arm[i, 1] - w[i, 1] * arm[i, 0]
        out[i] *= n[i, 0] * c0 + n[i, 1] * c1 + n[i, 2] * c2
    return out


@njit(f"{FV}, {FV}, {FV}, {FM}, {IV}, {FV}, {FM}, {FV}, {F}")
def offset_at(quat, mm, center, K, sel, down, w, beta, band):
    """kin/lash.py `LashIK.offset` for a plate at the quaternion `quat` (w, x, y, z) and `mm` off its center, in one call
    (the SIM's plant asks thousands of times a plant second). -> (a leg does not reach, (6,) crank − encoder)."""
    n = math.sqrt(quat[0] * quat[0] + quat[1] * quat[1] + quat[2] * quat[2] + quat[3] * quat[3])
    a, x, y, z = quat[0] / n, quat[1] / n, quat[2] / n, quat[3] / n
    R = np.array(
        (
            (a * a + x * x - y * y - z * z, 2 * (x * y - z * a), 2 * (x * z + y * a)),
            (2 * (x * y + z * a), a * a - x * x + y * y - z * z, 2 * (y * z - x * a)),
            (2 * (x * z - y * a), 2 * (y * z + x * a), a * a - x * x - y * y + z * z),
        )
    )
    pose = np.empty(6)
    pose[0], pose[1], pose[2] = mm[0], mm[1], mm[2]
    pose[3], pose[4], pose[5] = euler_rpy(R)
    cand, ok = np.empty((2, K.shape[0])), np.empty(K.shape[0], np.bool_)
    fill_candidates(pose, center, K, cand, ok)
    if not ok.all():
        return False, np.empty(K.shape[0])
    q = np.empty(K.shape[0])
    for i in range(K.shape[0]):
        q[i] = cand[sel[i], i]
    return True, beta / 2 * np.tanh(load(q, pose, center, down, K, w) / band)


@_njit(cache=True, error_model="numpy", nogil=True)
def fill_reach_many(poses, center, K, sel, q, ok):
    """`reach` at every row of poses (m, 6) into q (m, legs) and ok (m, legs): the same candidates kernel on each, a leg that cannot close NaN."""
    cand, okr = np.empty((2, K.shape[0])), np.empty(K.shape[0], np.bool_)
    for m in range(poses.shape[0]):
        fill_candidates(poses[m], center, K, cand, okr)
        for i in range(K.shape[0]):
            ok[m, i] = okr[i]
            q[m, i] = cand[sel[i], i] if okr[i] else np.nan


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


@_njit(cache=True, error_model="numpy", inline="always")
def _rx(s, c, v0, v1, v2):
    """Rx(θ)·v with s, c = sin, cos of θ."""
    return v0, c * v1 - s * v2, s * v1 + c * v2


@_njit(cache=True, error_model="numpy", inline="always")
def _ry(s, c, v0, v1, v2):
    """Ry(θ)·v."""
    return c * v0 + s * v2, v1, -s * v0 + c * v2


@_njit(cache=True, error_model="numpy", inline="always")
def _rz(s, c, v0, v1, v2):
    """Rz(θ)·v."""
    return c * v0 - s * v1, s * v0 + c * v1, v2


@_njit(cache=True, error_model="numpy", nogil=True)
def fill_jacobian(pose, center, K, sel, cand, ok, J):
    """CrankIK.jacobian into J (legs × 6): dθ/dx by implicit differentiation of the leg equation.

    Leg i: u = R(w − center) + center + p − pivot, a = u·e1, b = u·e2, k = (|u|² + c² − rod²)/(2c), and
    G(x, θ) = a cosθ + b sinθ − k = 0 at θ = the crank angle on the leg's branch. With
    g = cosθ e1 + sinθ e2 − u/c: G_x = g·u_x and G_θ = −a sinθ + b cosθ, so dθ/dx = −(g·u_x) / G_θ, where
    u_x = [I | ∂u/∂angle] (translation: identity; rotation: the three angle derivatives of R·(w − center), per deg).
    False (J unset) if a leg cannot close at pose; cand and ok are filled as fill_candidates fills them."""
    fill_candidates(pose, center, K, cand, ok)
    for i in range(K.shape[0]):
        if not ok[i]:
            return False
    sr, cr = _sincos(pose[3] * DEG)
    sp, cp = _sincos(pose[4] * DEG)
    sy, cy = _sincos(pose[5] * DEG)
    for i in range(K.shape[0]):
        k = K[i]
        d0, d1, d2 = k[0] - center[0], k[1] - center[1], k[2] - center[2]
        ex, ey, ez = _rx(sr, cr, d0, d1, d2)  # Rx·d
        fx, fy, fz = _ry(sp, cp, ex, ey, ez)  # Ry·Rx·d
        rx_, ry_, rz_ = _rz(sy, cy, fx, fy, fz)  # R·d
        # the angle derivatives of R·d: each rotation's own factor differentiated, the others as they are
        ax, ay, az = _ry(sp, cp, 0.0, -sr * d1 - cr * d2, cr * d1 - sr * d2)  # ∂Rx/∂roll·d, then Ry
        gr = _rz(sy, cy, ax, ay, az)
        gp = _rz(sy, cy, -sp * ex + cp * ez, 0.0, -cp * ex - sp * ez)  # ∂Ry/∂pitch·Rx·d
        gy = (-sy * fx - cy * fy, cy * fx - sy * fy, 0.0)  # ∂Rz/∂yaw·Ry·Rx·d
        u0 = rx_ + center[0] + pose[0] - k[3]
        u1 = ry_ + center[1] + pose[1] - k[4]
        u2 = rz_ + center[2] + pose[2] - k[5]
        a = u0 * k[6] + u1 * k[7] + u2 * k[8]
        b = u0 * k[9] + u1 * k[10] + u2 * k[11]
        c = k[12]
        th = cand[sel[i], i]
        st, ct = math.sin(th), math.cos(th)
        g0 = ct * k[6] + st * k[9] - u0 / c
        g1 = ct * k[7] + st * k[10] - u1 / c
        g2 = ct * k[8] + st * k[11] - u2 / c
        gth = -a * st + b * ct
        J[i, 0] = -g0 / gth
        J[i, 1] = -g1 / gth
        J[i, 2] = -g2 / gth
        J[i, 3] = -DEG * (gr[0] * g0 + gr[1] * g1 + gr[2] * g2) / gth
        J[i, 4] = -DEG * (gp[0] * g0 + gp[1] * g1 + gp[2] * g2) / gth
        J[i, 5] = -DEG * (gy[0] * g0 + gy[1] * g1 + gy[2] * g2) / gth
    return True


@njit(f"{FV}, {FV}, {FM}, {IV}")
def jacobian(pose, center, K, sel):
    """(legs × 6) dθ/dx at pose on the branches sel, and whether every leg closes there."""
    n = K.shape[0]
    cand, ok, J = np.empty((2, n)), np.empty(n, np.bool_), np.empty((n, 6))
    good = fill_jacobian(pose, center, K, sel, cand, ok, J)
    return J, good


@njit(f"{FV}, {FV}, {F}, int64, {IV}, {FV}, {FM}")
def newton(q, guess, tol, iters, sel, center, K):
    """CrankIK._newton: Newton on the crank residual, the analytic Jacobian at each iterate -> (status, x).
    status 0: converged (|wrap(q − θ(x))| < tol); 1: an iterate left the workspace, or the Jacobian is not
    finite, or iters ran out (x is then not a solution)."""
    n = K.shape[0]
    x = guess.copy()
    cand, ok, err = np.empty((2, n)), np.empty(n, np.bool_), np.empty(n)
    J = np.empty((n, 6))
    for _ in range(iters):
        good, e = _err(x, q, center, K, sel, cand, ok, err)
        if not good:
            return 1, x
        if e < tol:
            return 0, x
        if not fill_jacobian(x, center, K, sel, cand, ok, J):
            return 1, x
        d = np.linalg.solve(J, err)
        for i in range(6):
            x[i] = x[i] + d[i]
    return 1, x
