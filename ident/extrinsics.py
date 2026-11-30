"""Where each camera is, from a target at known places (docs/bringup.md §4): the under-plate camera from the plate's marker
pattern at the homing poses, the three rim cameras from a jig on the plate.

Balance holds a ball by the camera's position: 2 mm of camera offset leaves 2 of 400 trials unsettled, 5 mm 241 of 400 (the
sensitivity sweep, `catching/worlderr.py` cam_mm), so a camera must be known to well under 2 mm. The rig's CAD places it to a
few mm and a few tenths of a degree at best; this fits it. Resection: the pixels the target's points show at, against where a
camera at (eye + δ, axes turned by ρ, f·(1 + ε)) would show them; Gauss–Newton, finite-difference Jacobian.

The measure that matters is not the parameters (the principal point and the eye trade with a turn of the camera) but what the
host does with them: `plate_error`, the plate-plane point the estimated camera reads off the pixel of a point of the plate
the true camera sees (mm), and `ray_error` for a rim camera (mm at a distance).
"""

from __future__ import annotations

import copy
from typing import cast

import numpy as np

from balance.camera import Camera
from balance.extcam import ExtCam

from .marker import pixels

STEP = np.array([0.01, 0.01, 0.01, 1e-3, 1e-3, 1e-3, 1e-5, 0.01, 0.01])  # mm, deg, relative, px: the finite-difference steps


def _rot(r) -> np.ndarray:
    """Rotation matrix of the rotation vector r (deg)."""
    v = np.radians(np.asarray(r, float))
    a = np.linalg.norm(v)
    if a < 1e-12:
        return np.eye(3)
    k = v / a
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(a) * K + (1 - np.cos(a)) * K @ K


class ShiftedCamera(Camera):
    """A camera whose principal point is `pp` px off the sensor's centre (the rig's model keeps it at w/2, h/2): every pixel it
    reads or is given is the rig model's plus `pp`; the sensor (`w`, `h`, `in_image`) is the real one."""

    pp: np.ndarray

    def project(self, p, R, iters: int = 20):
        return super().project(p, R, iters) + self.pp

    def backproject(self, px, R, x, height):
        return super().backproject(np.asarray(px, float) - self.pp, R, x, height)

    def ray_of(self, px):
        return super().ray_of(np.asarray(px, float) - self.pp)


def _shifted(cam: Camera, pp) -> Camera:
    c = cast(ShiftedCamera, copy.copy(cam))
    c.__class__ = ShiftedCamera
    c.pp = np.asarray(pp, float) + (cam.pp if isinstance(cam, ShiftedCamera) else 0.0)
    return c


def moved(cam: Camera, d) -> Camera:
    """`cam` with its eye shifted by d[:3] mm, its axes turned by the rotation vector d[3:6] deg (about the eye, in the
    world frame), its focal length scaled by 1 + d[6], its principal point moved by d[7:9] px (if d has 9 entries;
    `ShiftedCamera`)."""
    d = np.asarray(d, float)
    if len(d) not in (7, 9):
        raise ValueError(f"moved: 7 (eye, turn, f) or 9 (and the principal point) numbers, not {len(d)}")
    c, R = copy.copy(cam), _rot(d[3:6])
    c.eye = cam.eye + d[:3]
    c.dir, c.up, c.right = R @ cam.dir, R @ cam.up, R @ cam.right
    c.f = cam.f * (1 + d[6])
    return c if len(d) == 7 else _shifted(c, d[7:9])


def solve(cam0: Camera, obs: list, local=None, sd_px: float = 0.3, iters: int = 8, principal_point: bool = True) -> tuple[np.ndarray, np.ndarray, float]:
    """(δ (9: eye, turn, f, principal point; 7 without it), its covariance, rms px) that makes `cam0` moved by δ show the markers `local` (plate frame; default the
    pattern, ident/marker.py) at the pixels of `obs`: [(plate pose mm/deg the target stood at, pixels (k, 2))]."""
    y = np.concatenate([np.asarray(px, float).ravel() for _, px in obs])
    ok = np.isfinite(y)  # NaN: a corner not seen (ident/marker.py: the fixed id set); only the seen coordinates count

    def f(d):
        c = moved(cam0, d)
        return np.concatenate([pixels(pose, c, local).ravel() for pose, _ in obs])[ok]

    n = 9 if principal_point else 7
    d = np.zeros(n)
    for _ in range(iters):
        r0 = f(d)
        J = np.stack([(f(d + h * e) - r0) / h for e, h in zip(np.eye(n), STEP[:n], strict=True)], 1)
        step = np.linalg.lstsq(J, y[ok] - r0, rcond=None)[0]
        d = d + step
        if np.abs(step / STEP[:n]).max() < 1e-2:
            break
    r = y[ok] - f(d)
    return d, np.linalg.inv(J.T @ J) * sd_px ** 2, float(np.sqrt(np.mean(r ** 2)))


def _stats(err: np.ndarray) -> dict:
    return {"rms": float(np.sqrt(np.mean(err ** 2))), "max": float(err.max())}


def plate_error(cam_true: Camera, cam_est: Camera, half: float = 100.0, n: int = 9, height: float = 0.0) -> dict:
    """mm: the plate-plane point `cam_est` reads off the pixel `cam_true` shows a level plate's point at, over an n × n grid of
    ±half mm — what the host's ball position is off by from the camera alone."""
    R, x = np.eye(3), cam_true.center
    err = []
    for u in np.linspace(-half, half, n):
        for v in np.linspace(-half, half, n):
            p = cam_true.center + np.array([u, v, cam_true.plate_top + height])
            px = cam_true.project(p, R)
            q = cam_est.backproject(px, R, x, height)
            err.append(np.hypot(q[0] - u, q[1] - v))
    return _stats(np.array(err))


def moved_ext(cam: ExtCam, d) -> ExtCam:
    """A rim camera with its mount (in the plate frame) shifted by d[:3] mm and turned by the rotation vector d[3:6] deg."""
    d = np.asarray(d, float)
    return ExtCam(cam.pos + d[:3], cam.rot @ _rot(d[3:6]).T, cam.spec)


def solve_ext(cam0: ExtCam, pts, px, sd_px: float = 0.4, iters: int = 8) -> tuple[np.ndarray, np.ndarray, float]:
    """(δ (6), covariance, rms px): the mount offset that makes `cam0` show the jig points `pts` (n × 3, plate frame mm) at
    the pixels `px` (n × 2)."""
    pts, y = np.asarray(pts, float), np.asarray(px, float).ravel()
    h = np.array([0.01, 0.01, 0.01, 1e-3, 1e-3, 1e-3])

    def f(d):
        return moved_ext(cam0, d).project(pts)[0].ravel()

    d = np.zeros(6)
    for _ in range(iters):
        r0 = f(d)
        J = np.stack([(f(d + k * e) - r0) / k for e, k in zip(np.eye(6), h, strict=True)], 1)
        step = np.linalg.lstsq(J, y - r0, rcond=None)[0]
        d = d + step
        if np.abs(step / h).max() < 1e-2:
            break
    return d, np.linalg.inv(J.T @ J) * sd_px ** 2, float(np.sqrt(np.mean((y - f(d)) ** 2)))


def ray_error(true: ExtCam, est: ExtCam, pts) -> dict:
    """mm: how far from the point P (plate frame, in the flight volume) the estimated camera's ray through the pixel the true
    camera shows P at passes — the lateral error a triangulation inherits from this camera."""
    pts = np.asarray(pts, float)
    uv = true.project(pts)[0]
    err = []
    for P, p in zip(pts, uv, strict=True):
        d = est.ray(p)
        v = P - est.pos
        err.append(np.linalg.norm(v - (v @ d) * d))
    return _stats(np.array(err))
