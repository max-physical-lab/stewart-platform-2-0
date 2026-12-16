"""The camera's noise from a marker run (docs/bringup.md §4).

`noise_px`: the markers' pixel scatter on a plate held still (per axis, rms about each marker's own mean): the
number plant/sensor.py CameraSpec.noise_px (ASSUMED 0.3) stands for."""

from __future__ import annotations

import numpy as np


def noise_px(run, a: float, b: float) -> float:
    """rms px scatter of the markers in frames that arrived in [a, b) host s (the plate still)."""
    px = np.array(
        [f for t, f in zip(run.frame_t, run.frame_px, strict=True) if a <= t < b and f is not None]
    )  # (F, N, 2), NaN unseen
    with np.errstate(invalid="ignore"):
        d = px - np.nanmean(px, 0)
    n = int(np.isfinite(d).sum())
    return float(np.sqrt(np.nansum(d**2) / max(n - 1, 1)))
