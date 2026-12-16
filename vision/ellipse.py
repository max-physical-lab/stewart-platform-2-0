"""A ball's outline: robust ellipse fit and the sphere's own center recovered from it.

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

import cv2
import numpy as np


def fit(pts: np.ndarray) -> tuple[float, float, float, float, float] | None:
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


def residual(pts: np.ndarray, e: tuple[float, float, float, float, float]) -> np.ndarray:
    """First-order distance (px) of each point from the ellipse, along its ray from the center (signed: + outside)."""
    cx, cy, a, b, phi = e
    c, s = np.cos(phi), np.sin(phi)
    d = pts - (cx, cy)
    x, y = d[:, 0] * c + d[:, 1] * s, -d[:, 0] * s + d[:, 1] * c
    rho = np.sqrt((x / a) ** 2 + (y / b) ** 2)
    return (rho - 1) * np.hypot(x, y) / np.maximum(rho, 1e-9)


def robust(pts: np.ndarray, floor: float = 0.6, iters: int = 4) -> tuple[tuple | None, np.ndarray]:
    """(ellipse, inlier mask): refit on the points within max(floor, 3 robust sigma) of the last fit, until it stops
    changing. Partly hidden outlines (a marker over the limb) and stray edges fall out as outliers."""
    keep = np.ones(len(pts), bool)
    e = fit(pts)
    for _ in range(iters):
        if e is None:
            return None, keep
        r = residual(pts, e)
        sig = 1.4826 * np.median(np.abs(r[keep] - np.median(r[keep])))
        new = np.abs(r) <= max(floor, 3 * sig)
        if new.sum() < 5 or (new == keep).all():
            break
        keep, e = new, fit(pts[new])
    return e, keep


def center_of(e: tuple[float, float, float, float, float], f: float, cx0: float, cy0: float) -> tuple[float, float]:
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
