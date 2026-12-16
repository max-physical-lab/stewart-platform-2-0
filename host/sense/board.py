"""VisionBoard: the plate's pose from the ChArUco board camd sees, as a source with four parameter blocks of its own.

    lens    (9)   host/sense/lens.py: the stored lens and a correction to it            refit: a new lens or camera
    camera  (6)   the camera's pose against the rig's (eye mm, turn deg: host/cal/extrinsics.moved); the camera never moves,
                  so it is fitted once with the mechanism and then held: the world's anchor (it also settles the board's
                  3-fold twin, host/cal/boardcal.first_guess)                           refit: the camera remounted
    map     (3N)  each corner's offset (mm, the board's own frame) from the printed layout: the print's scale and the sheet's
                  bumps (12-01: in-plane 0.23 mm rms, out of plane 0.40 mm rms, 0.83 mm worst; the held-out pixel error
                  0.64 -> 0.12 px with it, the acrylic's thickness made no difference)  refit: a new print
    place   (3)   the board on the plate: x, y mm, yaw deg                              refit: the board put down again
The target's definition (squares, square, marker, dictionary, surface) is vision/target.py's Target: a config, not a fit.

An observation is one still's corners: ids and raw pixels (the median of the frames at rest), with their pixel sigma.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from host.sense.geometry import lens as slabs_seen
from host.sense.geometry import pnp_pose
from host.sense.geometry import moved
from host.sense.marker import pixels, pose_from_pixels
from hw.camera import Camera
from vision.target import Printed, nominal, placed

from . import NotPlaceable
from . import lens as LN
from .lens import Lens

MIN_PNP, MIN_GUESSED = (
    4,
    3,
)  # corners a pose needs: from nothing (OpenCV's solvePnP asserts below 4), from a guess (6 coordinates)
SD = {"lens": LN.SD, "camera": np.array([5.0, 5.0, 5.0, 2.0, 2.0, 2.0]), "map": 0.5, "place": np.array([5.0, 5.0, 2.0])}


@dataclass(frozen=True)
class BoardObs:
    ids: np.ndarray  # (k,) ChArUco corner ids
    raw: np.ndarray  # (k, 2) raw pixels
    sd_px: float = 0.3  # the model's pixel sigma (the detection's own is ~0.02 px at rest: the rest is the model's)

    @property
    def sd(self) -> float:
        """The residual's unit: its pixel sigma."""
        return self.sd_px


class VisionBoard:
    name = "board"
    robust = True  # one of many noisy observations: the core's loss is robust (host/cal/geomsolve.py); PlateGap is the quadratic one

    def __init__(self, rig: dict, target: Printed, lens: Lens, through_cover: bool = True):
        self.target, self.lens0, self.through_cover = target, lens, through_cover
        self.cam0 = Camera(rig)
        self.cam1 = slabs_seen(self.cam0, target, through_cover)
        self.base = nominal(target, self.cam0.plate_top, self.cam0.plate_t)
        self.n = len(self.base)

    # ---- the blocks ----
    def sizes(self) -> dict[str, int]:
        return {"lens": len(LN.NAMES), "camera": 6, "map": 3 * self.n, "place": 3}

    def sd(self, block: str) -> np.ndarray:
        return np.broadcast_to(np.asarray(SD[block], float), (self.sizes()[block],)).copy()

    def zeros(self) -> dict[str, np.ndarray]:
        return {b: np.zeros(n) for b, n in self.sizes().items()}

    def touch(self, block: str, obs: BoardObs) -> np.ndarray:
        """(rows, block size) bool: which of an observation's residuals a block's entries move (the Jacobian's sparsity)."""
        rows, size = 2 * len(obs.ids), self.sizes()[block]
        if block != "map":
            return np.ones((rows, size), bool)
        t = np.zeros((rows, size), bool)
        for j, i in enumerate(obs.ids):
            t[2 * j : 2 * j + 2, 3 * i : 3 * i + 3] = True
        return t

    # ---- the model ----
    def camera(self, p: dict) -> Camera:
        return moved(self.cam1, [*p["camera"], 0.0])

    def corners(self, p: dict) -> np.ndarray:
        """(N, 3) plate-frame mm of every corner: the printed layout plus the map, then placed."""
        return placed(self.base + p["map"].reshape(-1, 3), [*p["place"], 0.0])

    def lens(self, p: dict) -> Lens:
        return self.lens0.corrected(p["lens"])

    def predict(self, pose, p: dict, ids) -> np.ndarray:
        """Raw pixels of corners `ids` with the plate at `pose` (mm, deg)."""
        return self.lens(p).to_raw(pixels(np.asarray(pose, float), self.camera(p), self.corners(p)[ids]), self.cam0)

    def residual(self, pose, p: dict, obs: BoardObs) -> np.ndarray:
        return (self.predict(pose, p, obs.ids) - obs.raw).ravel() / obs.sd_px

    def estimate(self, obs: BoardObs, p: dict, guess=None) -> tuple[np.ndarray, np.ndarray]:
        """The plate's pose from one observation (mm, deg) and its covariance. NotPlaceable: too few corners (MIN_PNP from nothing,
        MIN_GUESSED from a guess), or no PnP start from these."""
        need, seen = (
            MIN_PNP if guess is None else MIN_GUESSED,
            int(np.isfinite(np.asarray(obs.raw, float)).all(1).sum()),
        )
        if seen < need:
            raise NotPlaceable(f"{seen} corners seen: a pose needs {need}")
        px = self.lens(p).to_model(obs.raw, self.cam0)
        cam, L = self.camera(p), self.corners(p)[obs.ids]
        if guess is None:
            try:
                g = pnp_pose(cam, L, px)
            except (ValueError, cv2.error) as e:  # (host/cal/boardfit.py: a degenerate set; OpenCV's own assertion)
                raise NotPlaceable(f"no PnP start: {e}") from e
        else:
            g = np.asarray(guess, float)
        return pose_from_pixels(px, cam, L, g, sd_px=obs.sd_px, iters=10)

    # ---- the store's form ----
    def fold(self, p: dict) -> tuple[VisionBoard, dict]:
        """The lens correction folded into the lens (the other blocks are absolute): a board whose zero correction is `p`'s."""
        out = VisionBoard.__new__(VisionBoard)
        out.__dict__.update(self.__dict__)
        out.lens0 = self.lens(p)
        return out, {**p, "lens": np.zeros(len(LN.NAMES))}
