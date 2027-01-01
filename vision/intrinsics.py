"""The real lens: focal lengths, principal point and distortion from ChArUco frames (OpenCV's calibration), and the map from a
raw pixel to the pixel the rig's distortion-free pinhole (plant/camera.Camera) would have shown.

The listing says "102° distortion-free"; a 102° lens is not, and the model has no distortion term (docs/bringup.md open item 9).
So the board pipeline (host/cal/boardfit.py, host/cal/boardhome.py) works in the model's ideal pixels: a detected pixel is undistorted
with the measured K and dist to a direction, and that direction re-projected with the model's own f and center (`to_model`).

**Through the cover.** Calibrate with the camera in place, looking through `frame/cover` (2 mm, 3.5 mm above the lens): the
fit then absorbs the cover's shift as part of the lens (`through_cover`, and boardfit drops the cover from the model so it is
not counted twice). Hold the board (a printed ChArUco sheet on a flat backing, or the calibration plate's board) 100–250 mm away at ~15
views: tilted ±30°, covering the corners of the image; `rms` under ~0.3 px is a good calibration.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from hwc.ops import durable
from .target import Target, detect, detector

MIN_CORNERS = 12  # a view with fewer corners does not constrain its own pose: dropped


LENS_GOOD = 0.3  # px: a lens calibration at or under this rms is "good"


@dataclass(frozen=True)
class Intrinsics:
    K: np.ndarray  # 3 × 3, OpenCV's pixel convention (pixel i centered at i)
    dist: np.ndarray  # OpenCV's distortion coefficients (k1 k2 p1 p2 k3 [k4 k5 k6])
    size: tuple[int, int]  # w, h
    rms: float  # px: the calibration's reprojection rms
    views: int
    through_cover: bool = True

    def to_json(self) -> dict:
        return {
            "K": self.K.tolist(),
            "dist": self.dist.ravel().tolist(),
            "size": list(self.size),
            "rms": self.rms,
            "views": self.views,
            "through_cover": self.through_cover,
        }

    @staticmethod
    def from_json(d: dict) -> Intrinsics:
        return Intrinsics(
            np.array(d["K"], float),
            np.array(d["dist"], float),
            (int(d["size"][0]), int(d["size"][1])),
            float(d["rms"]),
            int(d["views"]),
            bool(d["through_cover"]),
        )

    def save(self, path: Path) -> None:
        durable.replace_file(path, json.dumps(self.to_json(), indent=1).encode())

    @staticmethod
    def load(path: Path) -> Intrinsics:
        return Intrinsics.from_json(json.loads(Path(path).read_text()))


def calibrate(target: Target, frames, through_cover: bool = True, rational: bool = False, K0=None) -> Intrinsics:
    """OpenCV's camera calibration from gray frames of the board (each view's corners -> its board-frame points).
    `rational`: the 8-coefficient model (wide lenses whose edge 5 coefficients leave over ~0.5 px).
    `K0`: hold the focal length and principal point at this K, fit the distortion only: for views that are all nearly face-on
    at one distance (the board on the plate), where f trades with the distance and the center with the camera's turn. Those
    trades are what host/calrun/boardcal.py's self-calibration fits anyway (the camera's pose, the board's scale)."""
    board, det = target.board(), detector(target)
    corners3 = np.asarray(board.getChessboardCorners(), np.float32)
    obj, img, size = [], [], None
    for gray in frames:
        size = (gray.shape[1], gray.shape[0])
        ids, px = detect(target, gray, det)
        if len(ids) >= MIN_CORNERS:
            obj.append(corners3[ids])
            img.append(px.astype(np.float32))
    if len(obj) < 3 or size is None:
        raise ValueError(
            f"{len(obj)} usable views (≥ {MIN_CORNERS} corners each): at least 3 are needed, 15 recommended"
        )
    flags = cv2.CALIB_RATIONAL_MODEL if rational else 0
    if K0 is not None:
        flags |= cv2.CALIB_USE_INTRINSIC_GUESS | cv2.CALIB_FIX_FOCAL_LENGTH | cv2.CALIB_FIX_PRINCIPAL_POINT
    K_in = np.eye(3) if K0 is None else np.array(K0, float)
    rms, K, dist, _, _ = cv2.calibrateCamera(obj, img, size, K_in, np.zeros(8 if rational else 5), flags=flags)
    return Intrinsics(np.asarray(K, float), np.asarray(dist, float).ravel(), size, float(rms), len(obj), through_cover)


def to_model(intr: Intrinsics, px, cam) -> np.ndarray:
    """(k, 2) raw OpenCV pixels -> the model's ideal pixels (hw/camera.py Camera.pixel_of: pixel i covers [i, i+1), center
    w/2, h/2, focal cam.f): the same directions, without the lens's distortion."""
    px = np.asarray(px, np.float64).reshape(-1, 1, 2)
    if len(px) == 0:
        return np.zeros((0, 2))
    n = cv2.undistortPoints(px, intr.K, intr.dist).reshape(-1, 2)  # normalized x right, y down
    return np.column_stack([cam.cx + cam.f * n[:, 0], cam.cy + cam.f * n[:, 1]])
