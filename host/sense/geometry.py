"""The camera's geometry the sense layer reads with: the pose change of a camera (`moved`), the lens slabs a board's light crosses
(`lens`) and the pinhole PnP start pose of a plate (`pnp_pose`). Pure functions of the rig's camera; host/cal/boardfit.py and
host/cal/extrinsics.py fit with them, host/sense/board.py reads with them."""

from __future__ import annotations

import copy

import cv2
import numpy as np

from core.rot import rotvec
from hw.camera import Camera
from kin.crank import pose_of
from vision.target import Printed


def lens(cam: Camera, target: Printed, through_cover: bool) -> Camera:
    """The rig's camera with the slabs the board's light actually crosses (and the lens's calibration has not absorbed)."""
    c = copy.copy(cam)
    if through_cover:
        c.cover_t = 0.0
    if target.surface == "under":
        c.plate_t = 0.0
    return c


def pnp_pose(cam: Camera, local: np.ndarray, px: np.ndarray) -> np.ndarray:
    """The plate pose (mm, deg) whose points `local` (plate frame) show at the ideal pixels px, by OpenCV's PnP on the pinhole
    alone (no slabs: within ~2 mm and a few tenths of a degree): the start of a refracting fit, from no guess at all."""
    K = cam.K
    ok, rvec, tvec = cv2.solvePnP(np.asarray(local, float), np.asarray(px, float), K, None, flags=cv2.SOLVEPNP_SQPNP)
    if not ok:
        raise ValueError("PnP failed: too few or degenerate corners")
    Rwc = np.column_stack([cam.right, -cam.up, cam.dir])  # the optical frame (x right, y down, z forward) in the world
    R = Rwc @ cv2.Rodrigues(rvec)[0]
    return pose_of(R, cam.eye + Rwc @ tvec.ravel() - cam.center)


def moved(cam: Camera, d) -> Camera:
    """`cam` with its eye shifted by d[:3] mm, its axes turned by the rotation vector d[3:6] deg (about the eye, in the
    world frame), its focal length scaled by 1 + d[6], its principal point moved by d[7:9] px (if d has 9 entries: Camera.shifted)."""
    d = np.asarray(d, float)
    if len(d) not in (7, 9):
        raise ValueError(f"moved: 7 (eye, turn, f) or 9 (and the principal point) numbers, not {len(d)}")
    c, R = copy.copy(cam), rotvec(np.radians(d[3:6]))
    c.eye = cam.eye + d[:3]
    c.dir, c.up, c.right = R @ cam.dir, R @ cam.up, R @ cam.right
    c.f = cam.f * (1 + d[6])
    return c if len(d) == 7 else c.shifted(d[7:9])
