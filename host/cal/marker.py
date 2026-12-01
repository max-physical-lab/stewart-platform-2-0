"""A camera frame of the calibration target on the plate: the ChArUco board's inner corners (vision/target.py, the board camd tracks).

On the real machine the board lies on the plate (`top`) and camd finds its corners; here the plant's camera model
(hw/camera.py) projects the corners at their fixed plate-frame positions through the true plate pose, with the camera's pixel
noise and latency (plant/sensor.py CameraSpec). The board's geometry is vision/target.py's Target: the layout below is derived
from it, not copied. Corner i is ChArUco id i; a frame carries the pixels of the corners it sees (`ids`, `marks`), and the analysers
take them as a fixed set of N_IDS points, NaN where a corner is not seen (`pad`). The marker is what a calibration needs that a ball
cannot give: the plate's pose from the camera alone (ident/latency.py, ident/camera.py), with no ball dynamics in between.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np

from kin.crank import pose_rotation
from hw.camera import Frame
from plant.sensor import Sensor
from vision.target import Target, nominal

MM = 1e-3
BOARD = Target()  # the board camd tracks (vision/target.py: 12×9 squares, 88 inner corners): the one source of the layout
MARKS = nominal(BOARD, 0.0, 0.0)[:, :2]  # (N_IDS, 2) plate-frame mm of each corner at the nominal placement (corner i = ChArUco id i)
N_IDS = len(MARKS)


@dataclass(frozen=True)
class MarkFrame(Frame):
    marks: np.ndarray | None = None  # (k, 2) pixels of the corners seen, noisy (k = len(ids))
    ids: np.ndarray | None = None  # (k,) the ChArUco ids of those corners


def local_of(cam, marks=MARKS) -> np.ndarray:
    """(N, 3) plate-frame mm of the corners on the plate's top (the surface the board lies on)."""
    return np.column_stack([np.asarray(marks, float), np.full(len(marks), cam.plate_top)])


def observe(px: np.ndarray, cam, noise_px: float, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """(ids, pixels): the points of `px` (N, 2, exact) inside the image, with the camera's pixel noise. Pure given rng."""
    vis = np.array([cam.in_image(u) for u in px], bool)
    ids = np.flatnonzero(vis)
    return ids, px[ids] + rng.normal(0, noise_px, (len(ids), 2))


def mean_seen(frames) -> np.ndarray:
    """Per corner, the mean over the frames (k, N, 2) that saw it (NaN where none did): (N, 2)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # a corner no frame saw: NaN, on purpose
        return np.nanmean(np.asarray(frames, float), axis=0)


def pad(ids, px, n: int = N_IDS) -> np.ndarray:
    """The fixed id set: (n, 2) pixels with the seen corners at their ids and NaN everywhere else."""
    out = np.full((n, 2), np.nan)
    if ids is not None and len(ids):
        out[np.asarray(ids, int)] = np.asarray(px, float)
    return out


class MarkerSensor(Sensor):
    def __init__(self, plant, marks=MARKS, spec=None, seed: int = 0, phase: float = 0.0, cam=None):
        super().__init__(plant, spec, seed, phase)
        self.local = local_of(self.cam, marks)
        if cam is not None:  # a camera other than the rig's (the hidden intrinsics of a test)
            self.cam = cam

    def _expose(self, t: float) -> Frame:
        p = self.plant
        R, x = p.plate_frame()
        pts = x / MM + (R @ self.local.T).T  # world mm
        px = np.array([self.cam.project(q, R) for q in pts])
        ready = t + self.spec.latency
        ids, seen = observe(px, self.cam, self.spec.noise_px, self.rng)
        if not len(ids):
            return MarkFrame(t, ready, None, np.zeros(2), ids=ids, marks=None)
        return MarkFrame(t, ready, seen[0], np.zeros(2), marks=seen, ids=ids)


def pixels(pose, cam, local=None) -> np.ndarray:
    """Where the corners show for a plate at `pose` (mm, deg; the camera model's frame): (N, 2)."""
    R = pose_rotation(*pose[3:])
    local = local_of(cam) if local is None else local
    return np.array([cam.project(cam.center + pose[:3] + R @ q, R) for q in local])


STEP = np.array([0.01, 0.01, 0.01, 1e-3, 1e-3, 1e-3])  # mm, deg: the finite-difference steps


def pose_from_pixels(px, cam, local, guess, sd_px: float = 0.3, iters: int = 6) -> tuple[np.ndarray, np.ndarray]:
    """The plate pose (mm, deg) whose corners best match px and its covariance (6 × 6, mm and deg): Gauss–Newton on the camera model,
    from `guess` (the setpoint will do). px (N, 2) may hold NaN for the corners not seen: only the finite coordinates count."""
    x, y = np.asarray(guess, float).copy(), np.asarray(px, float).ravel()
    ok = np.isfinite(y)
    if ok.sum() < 6:
        raise ValueError(f"pose_from_pixels: {int(ok.sum())} coordinates seen, 6 needed for a pose")
    for _ in range(iters):
        f0 = pixels(x, cam, local).ravel()[ok]
        J = np.stack([(pixels(x + h * e, cam, local).ravel()[ok] - f0) / h for e, h in zip(np.eye(6), STEP, strict=True)], 1)
        step = np.linalg.lstsq(J, y[ok] - f0, rcond=None)[0]
        x += step
        if np.abs(step / STEP).max() < 1e-2:
            break
    return x, np.linalg.inv(J.T @ J) * sd_px ** 2
