"""Where the camera is and where the board lies on the plate: fitted once, from the board seen at plate poses the host knows
(the "reference session", right after a calibration the encoders can be trusted for: bring-up §2's homing, or the per-leg
protocol). What host/cal/boardhome.py needs to read the plate's true pose from one frame later.

Unknowns (10): the camera's eye (3 mm) and turn (3, deg) about the rig's (host/cal/extrinsics.py `moved`, focal scale held at 1:
the lens is OpenCV's, vision/intrinsics.py), and the board's placement in the plate's plane (x, y mm, yaw deg, scale − 1:
vision/target.py `placed`; its height and tilt are the plate's surface). The pixels are the model's ideal ones
(`vision.intrinsics.to_model`), projected through the rig's refracting model (hw/camera.py; the cover dropped when the
intrinsics were taken through it, the plate dropped for a board stuck `under` it).

Why several poses: at one pose the camera's pose and the board's placement trade (one frame fixes only their product: the
user's "match once at a good pose" re-homes exactly that pose and no other). Camera fixed in the base, board riding the plate:
moving the plate (tilt, yaw, z) separates them (hand–eye). `calibrate.CAM_POSES` (24 certified poses, ±4° tilt, ±10° yaw,
z ± 19 mm) is the default plan; `cov` and the rms say whether it did.
"""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass

import cv2
import numpy as np

from hw.camera import Camera
from kin.crank import pose_of, pose_rotation
from vision.target import Target, nominal, placed

from .extrinsics import moved
from ..sense.marker import pixels

STEP = np.array([0.01, 0.01, 0.01, 1e-3, 1e-3, 1e-3, 0.01, 0.01, 1e-3, 1e-5])  # mm, deg, mm, deg, relative
NAMES = ("eye_x", "eye_y", "eye_z", "turn_x", "turn_y", "turn_z", "place_x", "place_y", "place_yaw", "scale")


def lens(cam: Camera, target: Target, through_cover: bool) -> Camera:
    """The rig's camera with the slabs the board's light actually crosses (and the lens's calibration has not absorbed)."""
    c = copy.copy(cam)
    if through_cover:
        c.cover_t = 0.0
    if target.surface == "under":
        c.plate_t = 0.0
    return c


@dataclass
class BoardCal:
    d: np.ndarray  # the 10 unknowns (NAMES)
    sd: np.ndarray | None  # their 1σ; None: not fitted here (a skipwatch baseline keeps no σ), and such a BoardCal is not serialised
    rms: float  # px, model pixels
    views: int
    target: Target
    through_cover: bool

    @classmethod
    def of_baseline(cls, cam, board, rms_px: float, views: int, target: dict | None, through_cover: bool) -> BoardCal:
        """The board as a fitted baseline (host/cal/skipwatch.py) or the store's board.model holds it: the judge's and applied.camera's
        one construction. A missing target is the default board (the store's older files)."""
        return cls(np.r_[cam, board].astype(float), None, float(rms_px), int(views), Target(**(target or {})), bool(through_cover))

    def camera(self, cam0: Camera) -> Camera:
        return moved(lens(cam0, self.target, self.through_cover), [*self.d[:6], 0.0])

    def local(self, cam0: Camera) -> np.ndarray:
        """(n, 3) plate-frame mm of every corner, row i = ChArUco id i."""
        return placed(nominal(self.target, cam0.plate_top, cam0.plate_t), self.d[6:])

    def to_json(self) -> dict:
        if self.sd is None:
            raise ValueError("a BoardCal without σ (a skipwatch baseline's board) is not serialisable")
        t = asdict(self.target)
        return {"params": dict(zip(NAMES, self.d.tolist(), strict=True)), "sd": dict(zip(NAMES, self.sd.tolist(), strict=True)), "rms_px": self.rms,
                "views": self.views, "target": t, "through_cover": self.through_cover}

    @staticmethod
    def from_json(j: dict) -> BoardCal:
        t = dict(j["target"])
        t["squares"] = tuple(t["squares"])
        return BoardCal(np.array([j["params"][k] for k in NAMES]), np.array([j["sd"][k] for k in NAMES]), float(j["rms_px"]),
                        int(j["views"]), Target(**t), bool(j["through_cover"]))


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


def initial_place(cam: Camera, base: np.ndarray, pose, ids, px) -> np.ndarray:
    """(x, y, yaw, 0): the placement one view implies at the plate's known pose (any yaw: a board put on by hand)."""
    seen = pnp_pose(cam, base[ids], px)  # the plate that would carry the nominal board where the board is seen
    R0, R1 = pose_rotation(*np.asarray(pose, float)[3:]), pose_rotation(*seen[3:])
    dR, dx = R0.T @ R1, R0.T @ (seen[:3] - np.asarray(pose, float)[:3])
    return np.array([dx[0], dx[1], np.degrees(np.arctan2(dR[1, 0], dR[0, 0])), 0.0])


def fit(cam0: Camera, target: Target, obs: list, through_cover: bool = True, sd_px: float = 0.3, iters: int = 12) -> BoardCal:
    """The camera's pose and the board's placement from obs = [(plate pose mm/deg, ids (k,), ideal pixels (k, 2))]."""
    if len(obs) < 3:
        raise ValueError(f"{len(obs)} views: the camera and the placement need ≥ 3 poses with tilt and yaw between them")
    cam1 = lens(cam0, target, through_cover)
    base = nominal(target, cam0.plate_top, cam0.plate_t)
    y = np.concatenate([np.asarray(px, float).ravel() for _, _, px in obs])

    def f(d):
        c, L = moved(cam1, [*d[:6], 0.0]), placed(base, d[6:])
        return np.concatenate([pixels(np.asarray(pose, float), c, L[ids]).ravel() for pose, ids, _ in obs])

    d = np.zeros(10)
    d[6:] = initial_place(cam1, base, *obs[0])
    J = np.zeros((len(y), 10))
    for _ in range(iters):
        r0 = f(d)
        J = np.stack([(f(d + h * e) - r0) / h for e, h in zip(np.eye(10), STEP, strict=True)], 1)
        step = np.linalg.lstsq(J, y - r0, rcond=None)[0]
        d = d + step
        if np.abs(step / STEP).max() < 1e-2:
            break
    r = y - f(d)
    rms = float(np.sqrt(np.mean(r ** 2)))
    cov = np.linalg.inv(J.T @ J) * max(sd_px, rms) ** 2
    return BoardCal(d, np.sqrt(np.diag(cov)), rms, len(obs), target, through_cover)
