"""balance/camera.py Camera.project in numba: the ray through both acrylic slabs found by iteration, then
its pixel. The same operations in the same order as the numpy (a 3-vector `@` and `np.linalg.norm` are
numpy's ((p0 + p1) + p2) and its square root, no fma; with a strided operand, a plate rotation's column
R[:, 2], Accelerate's ddot sums ((p0 + p2) + p1): measured, 2·10⁵ pairs each), so the same bits on this
Mac (tests/test_camkernel.py; elsewhere within a few ulp, tests/floatcmp.py). n² comes from the caller
(Python's `n ** 2`, not this compiler's power)."""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from kin.crankkernel import fma

fresh(__file__)


@numba.njit(inline="always")
def _dot(a0, a1, a2, b0, b1, b2):
    return a0 * b0 + a1 * b1 + a2 * b2


@numba.njit(inline="always")
def _dot_s(a0, a1, a2, b0, b1, b2):
    """`a @ b` with b strided (numpy's BLAS ddot on it)."""
    return a0 * b0 + a2 * b2 + a1 * b1


@numba.njit(inline="always")
def _slab(d0, d1, d2, n0, n1, n2, t, idx, idx2, strided):
    """camera.py slab_shift: the sideways offset of unit ray d crossing a flat slab (normal n, thickness t;
    `strided`: n is a strided view, as long as it is not negated: `-normal` is a new array)."""
    dn = _dot_s(d0, d1, d2, n0, n1, n2) if strided else _dot(d0, d1, d2, n0, n1, n2)
    c = abs(dn)
    if not dn > 0:
        n0, n1, n2, strided = -n0, -n1, -n2, False
    t0, t1, t2 = d0 - c * n0, d1 - c * n1, d2 - c * n2
    s = math.sqrt(1 - _dot(t0, t1, t2, t0, t1, t2) / idx2)
    i0, i1, i2 = t0 / idx + s * n0, t1 / idx + s * n1, t2 / idx + s * n2
    q = _dot_s(i0, i1, i2, n0, n1, n2) if strided else _dot(i0, i1, i2, n0, n1, n2)
    return t * (i0 / q - d0 / c), t * (i1 / q - d1 / c), t * (i2 / q - d2 / c)


@numba.njit(cache=True)
def project(p, eye, cover_n, cover_t, plate_n, plate_t, idx, idx2, iters, dirv, right, up, w2, h2, f, out, strided):
    """Camera.project's pixel of world point p (mm) into out (2,) (`strided`: plate_n a strided view)."""
    v0, v1, v2 = p[0] - eye[0], p[1] - eye[1], p[2] - eye[2]
    m = math.sqrt(_dot(v0, v1, v2, v0, v1, v2))
    d0, d1, d2 = v0 / m, v1 / m, v2 / m
    for _ in range(iters):
        a0, a1, a2 = _slab(d0, d1, d2, cover_n[0], cover_n[1], cover_n[2], cover_t, idx, idx2, False)
        b0, b1, b2 = _slab(d0, d1, d2, plate_n[0], plate_n[1], plate_n[2], plate_t, idx, idx2, strided)
        v0, v1, v2 = p[0] - eye[0] - (a0 + b0), p[1] - eye[1] - (a1 + b1), p[2] - eye[2] - (a2 + b2)
        m = math.sqrt(_dot(v0, v1, v2, v0, v1, v2))
        x0, x1, x2 = v0 / m, v1 / m, v2 / m
        e0, e1, e2 = x0 - d0, x1 - d1, x2 - d2
        if math.sqrt(_dot(e0, e1, e2, e0, e1, e2)) < 1e-12:
            break
        d0, d1, d2 = x0, x1, x2
    z = _dot(d0, d1, d2, dirv[0], dirv[1], dirv[2])
    out[0] = w2 + f * _dot(d0, d1, d2, right[0], right[1], right[2]) / z
    out[1] = h2 - f * _dot(d0, d1, d2, up[0], up[1], up[2]) / z
    return out


@numba.njit(inline="always")
def _ray(px0, px1, dirv, right, up, w2, h2, f):
    """Camera.ray_of: the unit ray of pixel (px0, px1)."""
    a, b = px0 - w2, px1 - h2
    v0, v1, v2 = (dirv[0] + (a * right[0] - b * up[0]) / f, dirv[1] + (a * right[1] - b * up[1]) / f,
                  dirv[2] + (a * right[2] - b * up[2]) / f)
    m = math.sqrt(_dot(v0, v1, v2, v0, v1, v2))
    return v0 / m, v1 / m, v2 / m


@numba.njit(inline="always")
def _shifted(d0, d1, d2, eye, cover_n, cover_t, plate_n, plate_t, idx, idx2, strided):
    """eye + Camera._shift(d, R): a point on the ray past both slabs."""
    a0, a1, a2 = _slab(d0, d1, d2, cover_n[0], cover_n[1], cover_n[2], cover_t, idx, idx2, False)
    b0, b1, b2 = _slab(d0, d1, d2, plate_n[0], plate_n[1], plate_n[2], plate_t, idx, idx2, strided)
    return eye[0] + (a0 + b0), eye[1] + (a1 + b1), eye[2] + (a2 + b2)


@numba.njit(inline="always")
def _rt(R, i, w0, w1, w2, c):
    """(R.T @ w)[i]: numpy's dgemv on a C-ordered R (R.T transposed: an fma chain), a plain row sum on an
    F-ordered one (measured, 4000 rotations each)."""
    if c:
        return fma(R[2, i], w2, fma(R[1, i], w1, R[0, i] * w0))
    return R[0, i] * w0 + R[1, i] * w1 + R[2, i] * w2


@numba.njit(cache=True)
def diameter(p, eye, cover_n, cover_t, plate_n, plate_t, idx, idx2, dirv, right, up, w2, h2, f, px0, px1, radius, strided):
    """Camera.diameter: the ray of pixel (px0, px1) (`ray_of`), the distance past the shifted eye, the
    outline's minor axis (px)."""
    d0, d1, d2 = _ray(px0, px1, dirv, right, up, w2, h2, f)
    a0, a1, a2 = _slab(d0, d1, d2, cover_n[0], cover_n[1], cover_n[2], cover_t, idx, idx2, False)
    b0, b1, b2 = _slab(d0, d1, d2, plate_n[0], plate_n[1], plate_n[2], plate_t, idx, idx2, strided)
    q0, q1, q2 = p[0] - eye[0] - (a0 + b0), p[1] - eye[1] - (a1 + b1), p[2] - eye[2] - (a2 + b2)
    dist = math.sqrt(_dot(q0, q1, q2, q0, q1, q2))
    sa, c = min(radius / dist, 1.0), _dot(d0, d1, d2, dirv[0], dirv[1], dirv[2])
    return 2 * f * sa / math.sqrt(c * c - sa * sa)


@numba.njit(cache=True)
def point(eye, cover_n, cover_t, plate_n, plate_t, idx, idx2, dirv, right, up, w2, h2, f, px0, px1, diam, radius,
          strided, out):
    """Camera.point: the ball's center (world mm) from its pixel and apparent diameter."""
    d0, d1, d2 = _ray(px0, px1, dirv, right, up, w2, h2, f)
    q0, q1, q2 = _shifted(d0, d1, d2, eye, cover_n, cover_t, plate_n, plate_t, idx, idx2, strided)
    k, c = diam / (2 * f), _dot(d0, d1, d2, dirv[0], dirv[1], dirv[2])
    dist = radius * math.sqrt(1 + k * k) / (k * c)  # Camera.distance
    out[0], out[1], out[2] = q0 + dist * d0, q1 + dist * d1, q2 + dist * d2
    return out


@numba.njit(cache=True)
def backproject(R, x, height, eye, cover_n, cover_t, plate_t, idx, idx2, dirv, right, up, w2, h2, f, px0, px1,
                plate_top, c, out):
    """Camera.backproject: where pixel (px0, px1)'s ray meets the plane `height` above the plate top (plate
    frame, mm); `c`: R is C-ordered (its normal column strided, R.T @ by dgemv)."""
    d0, d1, d2 = _ray(px0, px1, dirv, right, up, w2, h2, f)
    plate_n = R[:, 2]
    q0, q1, q2 = _shifted(d0, d1, d2, eye, cover_n, cover_t, plate_n, plate_t, idx, idx2, c)
    n0, n1, n2 = R[0, 2], R[1, 2], R[2, 2]
    e0, e1, e2 = q0 - x[0], q1 - x[1], q2 - x[2]
    num = plate_top + height - (_dot_s(n0, n1, n2, e0, e1, e2) if c else _dot(n0, n1, n2, e0, e1, e2))
    lam = num / (_dot_s(n0, n1, n2, d0, d1, d2) if c else _dot(n0, n1, n2, d0, d1, d2))
    w0, w1, w2_ = (q0 + lam * d0) - x[0], (q1 + lam * d1) - x[1], (q2 + lam * d2) - x[2]
    out[0], out[1], out[2] = _rt(R, 0, w0, w1, w2_, c), _rt(R, 1, w0, w1, w2_, c), _rt(R, 2, w0, w1, w2_, c)
    return out
