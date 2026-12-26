"""A ball's outline: robust tangent-cone fit and the sphere's own center recovered from it.

A sphere seen off the lens axis images to an ellipse whose center is NOT the image of the sphere's center (it lies
farther from the image center, by ~tan θ·sec²θ·α² in focal lengths: 5 px at the plate's edge for a ping-pong ball
near the plate, hw/camera.py's "up to ~1 mm"). The filters take the pixel as the center's projection and the
minor axis as the apparent diameter (`Camera.diameter`), so the detector must report exactly those: the tangent cone
of the sphere has the lens at its apex, its matrix Q (in focal-length units, the ellipse as the conic of the cone's
section at z = 1) has two equal eigenvalues of one sign and one of the other, and the eigenvector of the odd one is
the cone's axis (the eigenvector of the single negative one): through the sphere's center. `center_of` returns that
axis' pixel.
"""

from __future__ import annotations

from math import atan2, isfinite, sqrt

import cv2
import numpy as np

Ellipse = tuple[float, float, float, float, float]
Lens = tuple[float, float, float]  # f, principal x and y in the points' coordinates


def sphere(pts: np.ndarray, lens: Lens | None) -> Ellipse | None:
    """Fit a sphere's tangent cone (a circle in the image without a lens). None for a degenerate fit."""
    if len(pts) < 3:
        return None
    # Unit rays on the cone all project to the same length along its axis. Thus for a pixel (x,y) relative to
    # the principal point, sqrt(x²+y²+f²) = u x + v y + w. Squaring and completing the square gives the ellipse.
    f, ox, oy = lens if lens is not None else (0.0, 0.0, 0.0)
    xy = pts - (ox, oy)
    design = np.ones((len(pts), 3))
    design[:, :2] = xy
    rr = np.einsum("ij,ij->i", xy, xy)
    ok, coeff = cv2.solve(design, (rr if lens is None else np.sqrt(rr + f * f))[:, None], flags=cv2.DECOMP_QR)
    if not ok:
        return None
    u, v, w = map(float, coeff.ravel())
    if lens is None:
        x, y = u / 2, v / 2
        b2, k = w + x * x + y * y, 1.0
    else:
        q = 1 - u * u - v * v
        if q <= 0 or w <= 0:
            return None
        x, y = u * w / q, v * w / q
        b2, k = w * w / q - f * f, 1 / sqrt(q)
    if not isfinite(b2) or b2 <= 0:
        return None
    b = sqrt(b2)
    return ox + x, oy + y, b * k, b, atan2(y, x) if lens is not None else 0.0


def fit(pts: np.ndarray) -> Ellipse | None:
    """(cx, cy, a, b, phi): center, semi axes (a ≥ b), a's angle (rad) of the ellipse through pts (n × 2, n ≥ 5)."""
    if len(pts) < 5:
        return None
    (cx, cy), (w, h), ang = cv2.fitEllipseAMS(np.ascontiguousarray(pts, np.float32))
    a, b, phi = w / 2, h / 2, np.radians(ang)
    if min(a, b) <= 0 or not np.isfinite([cx, cy, a, b]).all():
        return None
    if b > a:
        a, b, phi = b, a, phi + np.pi / 2
    return float(cx), float(cy), float(a), float(b), float(phi)


def residual(pts: np.ndarray, e: Ellipse) -> np.ndarray:
    """First-order distance (px) of each point from the ellipse, along its ray from the center (signed: + outside)."""
    cx, cy, a, b, phi = e
    c, s = np.cos(phi), np.sin(phi)
    d = pts - (cx, cy)
    x, y = d[:, 0] * c + d[:, 1] * s, -d[:, 0] * s + d[:, 1] * c
    rho = np.sqrt((x / a) ** 2 + (y / b) ** 2)
    return (rho - 1) * np.hypot(x, y) / np.maximum(rho, 1e-9)


def robust(
    pts: np.ndarray, floor: float = 0.6, iters: int = 4, *, lens: Lens | None = None
) -> tuple[tuple | None, np.ndarray]:
    """(sphere outline, inlier mask): refit on the points within max(floor, 3 robust sigma) of the last fit, until it stops
    changing. Partly hidden outlines (a marker over the limb) and stray edges fall out as outliers."""
    keep = np.ones(len(pts), bool)
    e = sphere(pts, lens)
    for _ in range(iters):
        if e is None:
            return None, keep
        r = residual(pts, e)
        sig = 1.4826 * np.median(np.abs(r[keep] - np.median(r[keep])))
        new = np.abs(r) <= max(floor, 3 * sig)
        if new.sum() < 5 or (new == keep).all():
            break
        keep, e = new, sphere(pts[new], lens)
    return e, keep


def center_of(e: Ellipse, f: float, cx0: float, cy0: float) -> tuple[float, float]:
    """Pixel of the sphere's center, from the outline `e` (pixels, the model's convention) of a lens with focal length
    f px and principal point (cx0, cy0): the axis of the ellipse's cone (module doc)."""
    cx, cy, a, b, phi = e
    c, s = np.cos(phi), np.sin(phi)
    Rm = np.array([[c, -s], [s, c]])
    M = Rm @ np.diag([(f / a) ** 2, (f / b) ** 2]) @ Rm.T  # (p − e)ᵀ M (p − e) = 1 in focal-length units
    ce = np.array([(cx - cx0) / f, (cy - cy0) / f])
    Q = np.zeros((3, 3))
    Q[:2, :2] = M
    Q[:2, 2] = Q[2, :2] = -M @ ce
    Q[2, 2] = ce @ M @ ce - 1
    axis = np.linalg.eigh(Q)[1][
        :, 0
    ]  # signature (+, +, −): the single negative eigenvalue (ascending: first) is the axis'
    if abs(axis[2]) < 1e-6:
        return cx, cy
    return float(cx0 + f * axis[0] / axis[2]), float(cy0 + f * axis[1] / axis[2])
