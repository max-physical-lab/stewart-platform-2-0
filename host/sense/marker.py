"""A camera frame of the calibration target on the plate: the ChArUco board's inner corners (vision/plate.py, the board camd tracks).

On the real machine the board (the calibration plate, printed face down on the moving plate: `top`) lies on the plate and camd finds its
corners; the simulated frames are host/emu/markersensor.py's MarkerSensor, the same MarkFrame. The board's geometry is vision/target.py's
Target: the layout below is derived from it, not copied. The plate prints only the squares that fit its outline, so a corner is not always
there: `USABLE` says which (vision/target.py `usable`), and the real detector and the simulated camera both keep only those. Corner i is ChArUco id i; a frame carries the pixels of the corners it sees (`ids`, `marks`), and the analysers
take them as a fixed set of N_IDS points, NaN where a corner is not seen (`pad`). The marker is what a calibration needs that a ball
cannot give: the plate's pose from the camera alone (ident/latency.py, ident/camera.py), with no ball dynamics in between.
This module is the real path's: it imports no simulator (tests/test_real_no_sim_imports.py).
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np

from kin.crank import pose_rotation
from hw.camera import Frame
from vision.plate import PLATE_TARGET
from vision.target import nominal

BOARD = (
    PLATE_TARGET  # the board camd tracks (vision/plate.py: 18×18 squares of 15 mm, 289 inner corners, 137 of them on the print): the one source of the layout
)
MARKS = nominal(BOARD, 0.0, 0.0)[:, :2]  # (N_IDS, 2) plate-frame mm of each corner at the nominal placement (corner i = ChArUco id i)
N_IDS = len(MARKS)
USABLE = BOARD.usable()  # (N_IDS,) bool: the corners that are printed (the others are never seen)


@dataclass(frozen=True)
class MarkFrame(Frame):
    marks: np.ndarray | None = None  # (k, 2) pixels of the corners seen, noisy (k = len(ids))
    ids: np.ndarray | None = None  # (k,) the ChArUco ids of those corners


def need_ids(ids, n: int) -> None:
    """ValueError when a frame names a corner the stored board does not have: the frame is of another board than the calibration's (the plate
    replaced the paper board: refit, docs/hardware/camera.md). Without it the corners index past the stored layout as an IndexError."""
    if len(ids) and int(np.max(ids)) >= n:
        raise ValueError(
            f"a frame names corner id {int(np.max(ids))}, the stored board has {n} corners: the frame is of another board than the calibration's (refit)"
        )


def local_of(cam, marks=MARKS) -> np.ndarray:
    """(N, 3) plate-frame mm of the corners on the plate's top (the surface the board lies on)."""
    return np.column_stack([np.asarray(marks, float), np.full(len(marks), cam.plate_top)])


def observe(px: np.ndarray, cam, noise_px: float, rng: np.random.Generator, usable: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(ids, pixels): the points of `px` (N, 2, exact) inside the image and `usable` (default all), with the camera's pixel noise. Pure given rng."""
    vis = np.array([cam.in_image(u) for u in px], bool)
    if usable is not None:
        vis &= usable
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


def pixels(pose, cam, local=None) -> np.ndarray:
    """Where the corners show for a plate at `pose` (mm, deg; the camera model's frame): (N, 2)."""
    R = pose_rotation(*pose[3:])
    local = local_of(cam) if local is None else local
    return np.array([cam.project(cam.center + pose[:3] + R @ q, R) for q in local])


STEP = np.array([0.01, 0.01, 0.01, 1e-3, 1e-3, 1e-3])  # mm, deg: the finite-difference steps


def pose_from_pixels(px, cam, local, guess, sd_px: float = 0.3, iters: int = 6) -> tuple[np.ndarray, np.ndarray]:
    """The plate pose (mm, deg) whose corners best match px and its covariance (6 × 6, mm and deg): Gauss–Newton on the camera model,
    from `guess` (the setpoint will do). px (N, 2) may hold NaN for the corners not seen: only the finite coordinates count."""
    local = local_of(cam) if local is None else local
    if len(px) != len(local):
        raise ValueError(f"pose_from_pixels: {len(px)} pixel rows for {len(local)} corners (one board's ids on another's?)")
    x, y = np.asarray(guess, float).copy(), np.asarray(px, float).ravel()
    ok = np.isfinite(y)
    if ok.sum() < 6:
        raise ValueError(f"pose_from_pixels: {int(ok.sum())} coordinates seen, 6 needed for a pose")
    rows = np.flatnonzero(
        ok.reshape(-1, 2).any(1)
    )  # the corners with a coordinate seen: the others are not projected (a plate board has half of its ids unprinted)
    local = np.asarray(local, float)[rows]
    ok = ok.reshape(-1, 2)[rows].ravel()
    y = y.reshape(-1, 2)[rows].ravel()
    for _ in range(iters):
        f0 = pixels(x, cam, local).ravel()[ok]
        J = np.stack([(pixels(x + h * e, cam, local).ravel()[ok] - f0) / h for e, h in zip(np.eye(6), STEP, strict=True)], 1)
        step = np.linalg.lstsq(J, y[ok] - f0, rcond=None)[0]
        x += step
        if np.abs(step / STEP).max() < 1e-2:
            break
    return x, np.linalg.inv(J.T @ J) * sd_px**2
