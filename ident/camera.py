"""The camera's noise and its pose-from-markers use (docs/bringup.md §4).

`noise_px`: the markers' pixel scatter on a plate held still (per axis, rms about each marker's own mean): the
number plant/sensor.py CameraSpec.noise_px (ASSUMED 0.3) stands for, and what host/cal/marker.py `pose_from_pixels`
weighs a marker by. `pose_rows` turns the holds of a marker run into homing rows (host/cal/homing.py `add_pose`): the
plate's pose in the camera's frame, where the ball is seen, at setpoints the host held."""

from __future__ import annotations

import numpy as np

from host.cal.homing import Homing
from host.cal.marker import pose_from_pixels


def noise_px(run, a: float, b: float) -> float:
    """rms px scatter of the markers in frames that arrived in [a, b) host s (the plate still)."""
    px = np.array([f for t, f in zip(run.frame_t, run.frame_px, strict=True) if a <= t < b and f is not None])  # (F, N, 2), NaN unseen
    with np.errstate(invalid="ignore"):
        d = px - np.nanmean(px, 0)
    n = int(np.isfinite(d).sum())
    return float(np.sqrt(np.nansum(d ** 2) / max(n - 1, 1)))


def pose_rows(homing: Homing, holds, cam, local, sd_px: float, n_frames: int, trim=None) -> list:
    """Add one 6-row per hold ((setpoint, mean pixels) pairs: ident/sim.py hold_markers) and return the poses seen.
    The mean of n_frames frames has sd_px/√n_frames per coordinate."""
    poses = []
    for sp, px in holds:
        pose, cov = pose_from_pixels(px, cam, local, sp, sd_px / np.sqrt(n_frames))
        homing.add_pose(sp, pose, np.sqrt(np.diag(cov)), trim)
        poses.append(pose)
    return poses
