"""The lens as a parameter block: a stored calibration (vision/intrinsics.py Intrinsics) and a correction to it.

The board pipeline works in the model camera's ideal pixels (plant/camera.Camera: pinhole, its own f and center); the lens maps
between those and the raw pixels the sensor gives. `to_model` is vision/intrinsics.py's, `to_raw` its inverse, both through the
corrected K and distortion. The correction (9 numbers: fx, fy relative; cx, cy px; k1 k2 p1 p2 k3) is what the identification
fits with the camera in place, the board carried through the workspace by the platform (12-01: the stored lens was off by 1.45 %
in f and 14 px in cx; the held-out pixel error fell 0.84 -> 0.64 px; the rational 8-term model added nothing).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from vision.intrinsics import Intrinsics

NAMES = ("fx", "fy", "cx", "cy", "k1", "k2", "p1", "p2", "k3")
SD = np.array(
    [0.03, 0.03, 20.0, 20.0, 0.2, 0.2, 0.02, 0.02, 0.2]
)  # the prior on the correction: a hand-held calibration's spread
ITER = (
    cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS,
    50,
    1e-14,
)  # undistortPoints' default (5 steps) leaves 6e-4 px at the image corner


@dataclass(frozen=True)
class Lens:
    K: np.ndarray  # 3 x 3
    dist: np.ndarray  # k1 k2 p1 p2 k3

    @staticmethod
    def of(intr: Intrinsics) -> Lens:
        d = np.zeros(5)
        k = np.asarray(intr.dist, float).ravel()[:5]
        d[: len(k)] = k
        return Lens(np.array(intr.K, float), d)  # (copies: the store's arrays are not shared)

    def corrected(self, d) -> Lens:
        d = np.asarray(d, float)
        K = self.K.copy()
        K[0, 0] *= 1 + d[0]
        K[1, 1] *= 1 + d[1]
        K[0, 2] += d[2]
        K[1, 2] += d[3]
        return Lens(K, self.dist + d[4:9])

    def to_model(self, raw, cam) -> np.ndarray:
        """(k, 2) raw pixels -> the model camera's ideal pixels (the same directions, no distortion)."""
        raw = np.asarray(raw, np.float64).reshape(-1, 1, 2)
        if not len(raw):
            return np.zeros((0, 2))
        n = cv2.undistortPoints(raw, self.K, self.dist, R=None, P=None, criteria=ITER).reshape(-1, 2)
        return np.column_stack([cam.cx + cam.f * n[:, 0], cam.cy + cam.f * n[:, 1]])

    def to_raw(self, px, cam) -> np.ndarray:
        """(k, 2) model pixels -> raw pixels (to_model's inverse)."""
        px = np.asarray(px, float).reshape(-1, 2)
        if not len(px):
            return np.zeros((0, 2))
        n = np.column_stack([(px[:, 0] - cam.cx) / cam.f, (px[:, 1] - cam.cy) / cam.f, np.ones(len(px))])
        return cv2.projectPoints(n, np.zeros(3), np.zeros(3), self.K, self.dist)[0].reshape(-1, 2)

    def to_json(self) -> dict:
        return {"K": self.K.tolist(), "dist": self.dist.tolist()}

    @staticmethod
    def from_json(j: dict) -> Lens:
        return Lens(np.array(j["K"], float), np.array(j["dist"], float))
