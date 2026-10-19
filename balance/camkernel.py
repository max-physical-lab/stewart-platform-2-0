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


@numba.njit(cache=True)
def diameter(p, eye, cover_n, cover_t, plate_n, plate_t, idx, idx2, dirv, right, up, w2, h2, f, px0, px1, radius, strided):
    """Camera.diameter: the ray of pixel (px0, px1) (`ray_of`), the distance past the shifted eye, the
    outline's minor axis (px)."""
    a, b = px0 - w2, px1 - h2
    v0, v1, v2 = (dirv[0] + (a * right[0] - b * up[0]) / f, dirv[1] + (a * right[1] - b * up[1]) / f,
                  dirv[2] + (a * right[2] - b * up[2]) / f)
    m = math.sqrt(_dot(v0, v1, v2, v0, v1, v2))
    d0, d1, d2 = v0 / m, v1 / m, v2 / m
    a0, a1, a2 = _slab(d0, d1, d2, cover_n[0], cover_n[1], cover_n[2], cover_t, idx, idx2, False)
    b0, b1, b2 = _slab(d0, d1, d2, plate_n[0], plate_n[1], plate_n[2], plate_t, idx, idx2, strided)
    q0, q1, q2 = p[0] - eye[0] - (a0 + b0), p[1] - eye[1] - (a1 + b1), p[2] - eye[2] - (a2 + b2)
    dist = math.sqrt(_dot(q0, q1, q2, q0, q1, q2))
    sa, c = min(radius / dist, 1.0), _dot(d0, d1, d2, dirv[0], dirv[1], dirv[2])
    return 2 * f * sa / math.sqrt(c * c - sa * sa)
