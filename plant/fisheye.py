"""The equidistant (f-θ) fisheye of the external cameras: r = f·θ from the optical axis (plant/cameras.py `ExtSpec.fisheye`).

`ExtSpec.fisheye` is the full field of view in degrees along the sensor's long side, so f = (w / 2) / θmax px per rad with
θmax = half of it; the image circle (θ ≤ θmax) is cropped by the sensor's rectangle (the short side reaches (h/2)/f rad). The
angular resolution is f px/rad along the radius, and a little finer across it (f·θ / sin θ); the host's angular noise takes f.
Vectors here are in the camera's frame (x right, y down, z forward).
"""

from __future__ import annotations

import math

import numpy as np

FISHEYES = {"fish160": 160.0, "fish180": 180.0, "fish200": 200.0}  # full field of view along the long side, deg


def focal(w: int, deg: float) -> float:
    """px/rad of an equidistant lens of full field `deg` along a sensor w px across."""
    return 0.5 * w / math.radians(deg / 2)


def angle(c: np.ndarray) -> np.ndarray:
    """rad from the optical axis of camera-frame vectors c (..., 3)."""
    return np.arctan2(np.hypot(c[..., 0], c[..., 1]), c[..., 2])


def project(c: np.ndarray, f: float, w: int, h: int) -> np.ndarray:
    """(..., 2) pixels of camera-frame vectors c."""
    rho, th = np.hypot(c[..., 0], c[..., 1]), angle(c)
    with np.errstate(invalid="ignore", divide="ignore"):
        scale = np.where(rho > 1e-9, f * th / rho, f / np.maximum(np.abs(c[..., 2]), 1e-9))
    return np.stack([w / 2 + scale * c[..., 0], h / 2 + scale * c[..., 1]], -1)


def ray(uv: np.ndarray, f: float, w: int, h: int) -> np.ndarray:
    """Unit camera-frame directions of pixels uv (..., 2)."""
    u = np.stack([(uv[..., 0] - w / 2) / f, (uv[..., 1] - h / 2) / f], -1)
    r = np.hypot(u[..., 0], u[..., 1])
    with np.errstate(invalid="ignore", divide="ignore"):
        k = np.where(r > 1e-12, np.sin(r) / r, 1.0)
    return np.concatenate([u * k[..., None], np.cos(r)[..., None]], -1)


def diameter(dist: np.ndarray, radius: float, f: float) -> np.ndarray:
    """px: the ball's apparent diameter at distance `dist` (the radial scale is f px/rad): 2 f asin(R/d)."""
    return 2 * f * np.arcsin(np.minimum(radius / dist, 1.0))


def in_image(c: np.ndarray, f: float, w: int, h: int, deg: float) -> np.ndarray:
    """The vector's pixel is inside the sensor and inside the image circle (θ ≤ θmax)."""
    uv = project(c, f, w, h)
    with np.errstate(invalid="ignore"):
        return (
            (angle(c) <= math.radians(deg / 2))
            & (uv[..., 0] >= 0)
            & (uv[..., 0] <= w)
            & (uv[..., 1] >= 0)
            & (uv[..., 1] <= h)
        )
