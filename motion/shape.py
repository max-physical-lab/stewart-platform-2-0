"""Shaping: everything the machine is sent is θ (N × 6, deg) sampled every `dt`, no sample step faster than `vmax` (deg/s of crank).

`points` joins waypoints by minimum-jerk segments, each as short as the cap allows (peak speed 1.875 Δ / T); `cap` slows a whole
path down (a uniform time stretch: its shape kept) until it obeys the cap; `lead_in` puts a capped segment from where the legs
are to the path's start in front of it (the daemon starts a traj only where the legs are)."""

from __future__ import annotations

import numpy as np

from host.legs.safety import minjerk

__all__ = ["DT", "VMAX", "cap", "lead_in", "minjerk", "points", "resample", "segment", "speed"]

DT = 0.005  # s: the daemon's own tick (host/legs/record.py DT)
VMAX = 250.0  # deg/s of crank: the default cap
SAFE = 0.999  # aim just under the cap (the daemon allows 1.0001 of it)


def speed(traj: np.ndarray, dt: float) -> float:
    """The fastest sample step, deg/s (what the daemon checks)."""
    return float(np.abs(np.diff(traj, axis=0)).max() / dt) if len(traj) > 1 else 0.0


def segment(a: np.ndarray, b: np.ndarray, vmax: float, dt: float) -> np.ndarray:
    """a -> b (6,) by minimum jerk, as fast as the cap allows; the samples after a, ending exactly at b."""
    far = float(np.abs(b - a).max())
    if far == 0.0:
        return np.empty((0, 6))
    n = max(2, int(np.ceil(1.875 * far / (vmax * SAFE) / dt)))
    u = np.arange(1, n + 1) / n
    return a + (b - a) * minjerk(u)[:, None]


def points(start: np.ndarray, targets: list[np.ndarray], vmax: float, dt: float = DT, dwell: float = 0.0) -> np.ndarray:
    """From `start` through each target in turn (resting `dwell` s at each), every leg arriving together."""
    out, cur = [np.asarray(start, float)[None]], np.asarray(start, float)
    hold = int(round(dwell / dt))
    for t in targets:
        t = np.asarray(t, float)
        out.append(segment(cur, t, vmax, dt))
        out.append(np.repeat(t[None], hold, 0))
        cur = t
    return np.concatenate(out)


def cap(traj: np.ndarray, dt: float, vmax: float, fit: bool = False) -> tuple[np.ndarray, float]:
    """`traj` stretched in time (linear resampling) until no sample step passes `vmax`; (the path, the stretch factor). `fit`:
    also squeezed when slower, so its fastest step is the cap (a waypoint segment's timing is the cap's, not the sampling's)."""
    traj = np.asarray(traj, float)
    k = speed(traj, dt) / (vmax * SAFE)
    if k == 0.0 or (k <= 1.0 and not fit):
        return traj, 1.0
    t = np.arange(len(traj)) * dt
    u = np.linspace(0.0, t[-1], max(1, int(np.ceil(t[-1] * k / dt))) + 1)  # each step ≤ dt / k of the old time: ≤ the cap
    return np.stack([np.interp(u, t, traj[:, i]) for i in range(traj.shape[1])], 1), k


def resample(path: np.ndarray, dt0: float, dt: float) -> np.ndarray:
    """A path sampled every dt0 s, resampled every dt s (linear)."""
    if abs(dt0 - dt) < 1e-12:
        return path
    t0, t = np.arange(len(path)) * dt0, np.arange(0.0, (len(path) - 1) * dt0 + dt / 2, dt)
    return np.stack([np.interp(t, t0, path[:, i]) for i in range(path.shape[1])], 1)


def lead_in(now: np.ndarray, traj: np.ndarray, vmax: float, dt: float = DT) -> np.ndarray:
    """`traj` with a capped segment from `now` (where the legs are) to its start in front."""
    return np.concatenate([np.asarray(now, float)[None], segment(np.asarray(now, float), traj[0], vmax, dt), traj[1:]])
