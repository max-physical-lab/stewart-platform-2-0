"""The legs' closed-form IK and forward chain as compiled scalar kernels
(numba): the former web/kin/leg.js line by line (deleted with the
browser's IK), so a solve costs microseconds, not numpy's per-call
overhead (~150 small array operations: ~0.9 ms).

Arrays per leg (space/kin.Legs builds them): P, W 6×3 joint points and unit
axes (A Rc R1 Rr R2 R3), lower, upper, d0 (rod direction at zero), pivot,
e1, e2, ref (3), rod, c (scalars). A transform is R 3×3, t 3.
"""

from __future__ import annotations

import math

import numpy as np
from numba import njit as _njit


def njit(**kw):
    """Compiled once, cached; float division as numpy (inf/nan, as JS), not raising; without
    the GIL (only these kernels: coal's queries hold it, so parallel walks take processes)."""
    return _njit(cache=True, error_model="numpy", nogil=True, **kw)

POS_TOL, ROT_TOL, G2_TOL = 1e-6, 1e-5, 1e-9  # mm, rad: closure (PK2 near a lock leaves ~3e-6 rad); PK2's g2 ≥ −G2_TOL


# 3-vectors as tuples (stack values: an array per temporary costs ~50 ns and a
# leg solve has ~70), 3×3 as arrays; numba's `@` dispatches to BLAS (~0.5 µs on 3×3)
@njit(inline="always")
def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


@njit(inline="always")
def _cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


@njit(inline="always")
def _sub(a, b):
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


@njit(inline="always")
def _add(a, b):
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


@njit(inline="always")
def _sc(k, a):
    return k * a[0], k * a[1], k * a[2]


@njit(inline="always")
def _mv(A, v):
    return (A[0, 0] * v[0] + A[0, 1] * v[1] + A[0, 2] * v[2], A[1, 0] * v[0] + A[1, 1] * v[1] + A[1, 2] * v[2],
            A[2, 0] * v[0] + A[2, 1] * v[1] + A[2, 2] * v[2])


@njit(inline="always")
def _mtv(A, v):
    return (A[0, 0] * v[0] + A[1, 0] * v[1] + A[2, 0] * v[2], A[0, 1] * v[0] + A[1, 1] * v[1] + A[2, 1] * v[2],
            A[0, 2] * v[0] + A[1, 2] * v[1] + A[2, 2] * v[2])


@njit(inline="always")
def _mm(A, B, out):
    for i in range(3):
        for j in range(3):
            out[i, j] = A[i, 0] * B[0, j] + A[i, 1] * B[1, j] + A[i, 2] * B[2, j]
    return out


@njit(inline="always")
def _mtm(A, B, out):
    """Aᵀ·B."""
    for i in range(3):
        for j in range(3):
            out[i, j] = A[0, i] * B[0, j] + A[1, i] * B[1, j] + A[2, i] * B[2, j]
    return out


@njit(inline="always")
def _wrap(x):
    return math.atan2(math.sin(x), math.cos(x))


@njit()
def _rot(w, q, R):
    x, y, z = w[0], w[1], w[2]
    c, s = math.cos(q), math.sin(q)
    v = 1 - c
    R[0, 0], R[0, 1], R[0, 2] = c + x * x * v, x * y * v - z * s, x * z * v + y * s
    R[1, 0], R[1, 1], R[1, 2] = y * x * v + z * s, c + y * y * v, y * z * v - x * s
    R[2, 0], R[2, 1], R[2, 2] = z * x * v - y * s, z * y * v + x * s, c + z * z * v


@njit()
def forward(P, W, q, R, t):
    """Body transforms T_k = screw(J1,q1)·…·screw(Jk,qk) -> R 6×3×3, t 6×3 (filled)."""
    S, st = np.empty((3, 3)), np.empty(3)
    for k in range(6):
        _rot(W[k], q[k], S)
        for i in range(3):  # screw: rotate about the line through P[k]
            st[i] = P[k, i] - (S[i, 0] * P[k, 0] + S[i, 1] * P[k, 1] + S[i, 2] * P[k, 2])
        if k == 0:
            R[0], t[0] = S, st
            continue
        for i in range(3):
            t[k, i] = R[k - 1, i, 0] * st[0] + R[k - 1, i, 1] * st[1] + R[k - 1, i, 2] * st[2] + t[k - 1, i]
            for j in range(3):
                R[k, i, j] = R[k - 1, i, 0] * S[0, j] + R[k - 1, i, 1] * S[1, j] + R[k - 1, i, 2] * S[2, j]


@njit()
def _pk1(w, u, v):
    up = _sub(u, _sc(_dot(w, u), w))
    vp = _sub(v, _sc(_dot(w, v), w))
    return math.atan2(_dot(w, _cross(up, vp)), _dot(up, vp))


@njit()
def _pk2_nearest(w1, w2, p, q, prev0, prev1):
    """(a, b) with Rot(w1,a)·Rot(w2,b)·p = q nearest (prev0, prev1), the
    first on a tie -> (a, b, ok)."""
    c = _dot(w1, w2)
    den = c * c - 1
    alpha = (c * _dot(w2, p) - _dot(w1, q)) / den
    beta = (c * _dot(w1, q) - _dot(w2, p)) / den
    n = _cross(w1, w2)
    g2 = (_dot(p, p) - alpha * alpha - beta * beta - 2 * alpha * beta * c) / _dot(n, n)
    if not g2 >= -G2_TOL:  # also NaN
        return 0.0, 0.0, False
    g = math.sqrt(max(0.0, g2))
    best, ba, bb = math.inf, 0.0, 0.0
    for s in (g, -g):
        z = _add(_add(_sc(alpha, w1), _sc(beta, w2)), _sc(s, n))
        a, b = _pk1(w1, z, q), _pk1(w2, p, z)
        d = _wrap(a - prev0) ** 2 + _wrap(b - prev1) ** 2
        if d < best:
            best, ba, bb = d, a, b
    return ba, bb, best < math.inf


@njit()
def _rot_dist(A, B):
    M = np.empty((3, 3))
    for i in range(3):
        for j in range(3):
            M[i, j] = A[i, 0] * B[j, 0] + A[i, 1] * B[j, 1] + A[i, 2] * B[j, 2]
    s = math.sqrt((M[2, 1] - M[1, 2]) ** 2 + (M[0, 2] - M[2, 0]) ** 2 + (M[1, 0] - M[0, 1]) ** 2) / 2
    return math.atan2(s, (M[0, 0] + M[1, 1] + M[2, 2] - 1) / 2)


@njit()
def gimbal(P, W, ref, a, rc, r1, Rt, prev, q, work):
    """The upper gimbal [Rr, R2, R3] taking the rod, set by the lower joints
    (a, rc, r1), to the mount at Rt, nearest prev -> q filled (all six), ok.
    Exact only where the lower joints close the loop (solve_leg)."""
    S, G, A, B, M, R, t, _ = work
    q[:] = 0.0
    q[0], q[1], q[2] = a, rc, r1
    forward(P, W, q, R, t)
    _mtm(R[2], Rt, G)  # Rot(Rr)·Rot(R2)·Rot(R3) must equal G
    u0, u1, ok = _pk2_nearest(W[3], W[4], W[5], _mv(G, W[5]), prev[3], prev[4])
    if not ok:
        return False
    _rot(W[3], u0, A)
    _rot(W[4], u1, B)
    _mtm(_mm(A, B, M), G, S)  # H = (A·B)ᵀ·G, in S
    q[3], q[4], q[5] = u0, u1, _pk1(W[5], ref, _mv(S, ref))
    return True


@njit()
def gimbals(P, W, ref, low, Rt, prev, q, ok):
    """Every leg's gimbal: low 6×3, Rt 6×3×3, prev 6×6 -> q 6×6, ok 6 (filled)."""
    work = _work()
    for i in range(6):
        ok[i] = gimbal(P[i], W[i], ref[i], low[i, 0], low[i, 1], low[i, 2], Rt[i], prev[i], q[i], work)


@njit()
def solve_leg(P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, Rt, tt, prev, branch, q, work):
    """Joint vector putting the mount body at (Rt, tt) from prev, on crank
    branch `branch` (±1; 0: the nearest) -> q filled (prev where it fails),
    returns (ok, branch taken ±1, flip: the other branch was nearer).
    work: scratch (_work())."""
    S, G, A, B, M, R, t, qq = work
    q[:] = prev
    ut = _add(_mv(Rt, upper), tt)
    u = _sub(ut, pivot)
    a, b = _dot(u, e1), _dot(u, e2)
    h = math.hypot(a, b)
    k = (_dot(u, u) + c * c - rod * rod) / (2 * c)
    if not abs(k) <= h:
        return False, 0, False
    base, d = math.atan2(b, a), math.acos(k / h)
    c0, c1 = _wrap(base - d), _wrap(base + d)
    g0, g1 = abs(_wrap(c0 - prev[0])), abs(_wrap(c1 - prev[0]))
    near = 1 if g1 < g0 else 0
    pick = near if branch == 0 else (1 if branch > 0 else 0)
    th = c1 if pick == 1 else c0
    flip = (g1 if pick == 1 else g0) > min(g0, g1) + 1e-12
    _rot(W[0], th, S)
    lw = _add(_mv(S, lower), _sub(P[0], _mv(S, P[0])))  # the crank's lower joint
    aim = _sub(ut, lw)
    aim = _sc(1 / math.sqrt(_dot(aim, aim)), aim)
    l0, l1, ok = _pk2_nearest(W[1], W[2], d0, _mtv(S, aim), prev[1], prev[2])
    if not ok:
        return False, 0, False
    if not gimbal(P, W, ref, th, l0, l1, Rt, prev, qq, work):
        return False, 0, False
    forward(P, W, qq, R, t)
    pe = _sub(_add(_mv(R[5], upper), t[5]), ut)
    if not (math.sqrt(_dot(pe, pe)) < POS_TOL and _rot_dist(Rt, R[5]) < ROT_TOL):
        return False, 0, False
    q[:] = qq
    return True, (1 if pick == 1 else -1), flip


@njit()
def _work():
    return (np.empty((3, 3)), np.empty((3, 3)), np.empty((3, 3)), np.empty((3, 3)), np.empty((3, 3)),
            np.empty((6, 3, 3)), np.empty((6, 3)), np.empty(6))


@njit()
def solve_legs(P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, Rt, tt, prev, branch, q, ok, br, flip):
    """Every leg of every pose: Rt B×6×3×3, tt B×6×3, prev B×6×6, branch 6
    -> q B×6×6, ok, br, flip B×6 (filled)."""
    work = _work()
    for n in range(Rt.shape[0]):
        for i in range(6):
            ok[n, i], br[n, i], flip[n, i] = solve_leg(
                P[i], W[i], lower[i], upper[i], d0[i], rod[i], pivot[i], c[i], e1[i], e2[i], ref[i],
                Rt[n, i], tt[n, i], prev[n, i], branch[i], q[n, i], work)


@njit()
def forward_legs(P, W, q, R, t):
    """q B×6×6 -> R B×6×6×3×3, t B×6×6×3 (filled)."""
    for n in range(q.shape[0]):
        for i in range(6):
            forward(P[i], W[i], q[n, i], R[n, i], t[n, i])


@njit()
def pose_T(pose, center, R, t):
    """Poses B×6 (mm, deg) about `center` -> R B×3×3, t B×3 (filled):
    R = Rz(yaw)·Ry(pitch)·Rx(roll), t = center − R·center + xyz."""
    X, Y, Z = np.empty((3, 3)), np.empty((3, 3)), np.empty((3, 3))
    ex, ey, ez = np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), np.array([0, 0, 1.0])
    d = math.pi / 180
    for n in range(pose.shape[0]):
        _rot(ez, pose[n, 5] * d, Z)
        _rot(ey, pose[n, 4] * d, Y)
        _rot(ex, pose[n, 3] * d, X)
        _mm(Z, _mm(Y, X, np.empty((3, 3))), R[n])
        m = _mv(R[n], center)
        for j in range(3):
            t[n, j] = center[j] - m[j] + pose[n, j]


@njit()
def targets(pose, center, MR, Mt, Rp, tp, Rt, tt):
    """The plate's pose transform (Rp B×3×3, tp B×3) and each mount's target
    Tp·M_i (Rt B×6×3×3, tt B×6×3), filled."""
    pose_T(pose, center, Rp, tp)
    for n in range(pose.shape[0]):
        for i in range(6):
            _mm(Rp[n], MR[i], Rt[n, i])
            m = _mv(Rp[n], Mt[i])
            for j in range(3):
                tt[n, i, j] = m[j] + tp[n, j]


@njit()
def extremes(pose, center, e, rho, out):
    """The twelve extremes of the error ball around `pose` (space/error.py) -> out 12×6
    (filled): ±e along x y z, then the turns ±e/ρ about the world axes through
    the rotation center (euler angles kept within 180° of the pose's)."""
    R, t, S, M = np.empty((1, 3, 3)), np.empty((1, 3)), np.empty((3, 3)), np.empty((3, 3))
    pose_T(pose.reshape(1, 6), center, R, t)
    ax, d = np.zeros(3), math.pi / 180
    for n, s in enumerate((1.0, -1.0)):
        for k in range(3):
            o = out[6 * n + k]
            o[:] = pose
            o[k] += s * e
        for k in range(3):
            ax[:] = 0.0
            ax[k] = 1.0
            _rot(ax, s * e / rho, S)
            _mm(S, R[0], M)
            a = (math.atan2(M[2, 1], M[2, 2]) / d, -math.asin(min(1.0, max(-1.0, M[2, 0]))) / d,
                 math.atan2(M[1, 0], M[0, 0]) / d)
            o = out[6 * n + 3 + k]
            o[:3] = pose[:3]
            for j in range(3):
                o[3 + j] = pose[3 + j] + _wrap((a[j] - pose[3 + j]) * d) / d
