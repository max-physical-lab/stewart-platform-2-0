"""How far a plate was from the setpoint it was told over a stretch of a run: the one number an agent reads for "did it do what I commanded"
(`meta.tracking` of a script's recording, written once at its export by host/served/tape_export.py; the CLI's `run` and `runs list` only read it)."""

from __future__ import annotations

import numpy as np


def summary(t, pose, setpoint, start: float | None = None, end: float | None = None) -> dict | None:
    """From the samples with t in [start, end] (the whole run when None): their length in seconds and count, and the distance from the setpoint,
    translation (mm, the norm of x y z) and rotation (deg, the largest of roll pitch yaw): the worst and the rms. None with fewer than two samples."""
    t = np.asarray(t, float)
    keep = np.ones(len(t), bool) if start is None or end is None else (t >= start) & (t <= end)
    if keep.sum() < 2:
        return None
    d = np.asarray(pose, float)[keep] - np.asarray(setpoint, float)[keep]
    mm, deg = np.linalg.norm(d[:, :3], axis=1), np.abs(d[:, 3:]).max(axis=1)
    ts = t[keep]
    return {
        "secs": round(float(ts[-1] - ts[0]), 3),
        "samples": int(keep.sum()),
        "track_mm": {"max": round(float(mm.max()), 3), "rms": round(float(np.sqrt((mm**2).mean())), 3)},
        "track_deg": {"max": round(float(deg.max()), 3), "rms": round(float(np.sqrt((deg**2).mean())), 3)},
    }
