"""The camera's latency (exposure → the host has the frame): the delay that lines the markers' pixels up with the
plate the encoders report.

Cross-check of host/camera/visiondelay.py (the production τ, from the judged crank angles); both on one sim run: tests/test_tau_estimators.py.

A plate moved by a multisine (`excite`) shows markers (host/sense/marker.py) whose pixels are a known function of its pose:
the encoders' cranks at the frame's exposure → FK → the camera model. The frame arrives τ late, so the observed
pixels at arrival time s match the prediction at s − τ. `estimate` scans τ, with an offset per marker and axis taken
out (the encoder zero error and the camera's mounting tilt only shift the pixels); the minimum is refined by a
parabola through its neighbours. Needs only a Run (host/tapes/runlog.py) and the rig: the same on the real machine.
τ is on the reads' clock: the G474 stamps a read when its reply is in, after the drive sampled it (0.3–0.5 ms in the
emulated machine), so τ comes out that much under the camera's own: the delay the host lines frames up by.
"""

from __future__ import annotations

import warnings

import numpy as np

from kin.crank import CrankIK, pose_rotation
from core.peak import parabola_vertex
from core.profile import smoothstep

from host.cal.calibrate import HOME

GRID = 2e-3  # s: the scan's step, then parabolic
FINE = 1 / 400  # s: the encoder track's grid


def excite(t: float) -> np.ndarray:
    """A pose (mm, deg) about home at s after the start: three incommensurate sines, faded in over 1 s (no jump)."""
    f = smoothstep(t)
    return f * (
        HOME
        + np.array(
            [
                0.0,
                0.0,
                0.0,
                6 * np.sin(2 * np.pi * 2.3 * t),
                5 * np.sin(2 * np.pi * 1.7 * t + 0.7),
                4 * np.sin(2 * np.pi * 1.1 * t + 1.9),
            ]
        )
    )


def track(run, ik: CrankIK, trim=None) -> tuple[np.ndarray, np.ndarray]:
    """(t, pose mm/deg) on a FINE grid: each leg's reads interpolated linearly, then FK (the host's own)."""
    legs = [run.reads(i) for i in range(6)]
    t0, t1 = max(t[0] for t, _ in legs), min(t[-1] for t, _ in legs)
    grid = np.arange(t0, t1, FINE)
    q = np.column_stack([np.interp(grid, t, v) for t, v in legs]) + (0.0 if trim is None else trim)
    poses, guess = [], run.setpoint[len(run.setpoint) // 2]
    for row in q:
        guess = ik.forward(row, guess)
        poses.append(guess)
    return grid, np.array(poses)


def predict(poses: np.ndarray, cam, local: np.ndarray) -> np.ndarray:
    """(G, k, 2) pixels of the markers `local` (plate frame, k × 3 mm) for each pose."""
    out = np.empty((len(poses), len(local), 2))
    for g, p in enumerate(poses):
        R = pose_rotation(*p[3:])
        for m, q in enumerate(local):
            out[g, m] = cam.project(cam.center + p[:3] + R @ q, R)
    return out


class NoMinimum(ValueError):
    """The scan of τ did not bracket a minimum: there is no τ to report."""


def estimate(run, ik: CrankIK, cam, local: np.ndarray, span=(0.0, 0.1), skip: float = 1.0, trim=None) -> dict:
    """τ (s) and its 1σ from the markers' frames after `skip` s of the track; `local`: the markers (k × 3 mm); `trim`: the encoders'
    zero error the host takes out of every read (crank rad, 6), so the track is the host's own (None: none). NoMinimum: the best τ
    is at an edge of `span`, or the cost has no minimum there."""
    grid, poses = track(run, ik, trim)
    pred = predict(poses, cam, local)
    keep = [
        (t, px)
        for t, px in zip(run.frame_t, run.frame_px, strict=True)
        if px is not None and t > grid[0] + skip + span[1] and t < grid[-1]
    ]
    ts, obs = (
        np.array([t for t, _ in keep]),
        np.array([px for _, px in keep]),
    )  # (F,), (F, N, 2): NaN where a corner is unseen
    seen = np.isfinite(obs)
    n_seen = int(seen.sum())
    m_seen = int(seen.any(0).any(-1).sum())  # the corners with any coordinate seen: the offsets taken out

    def cost(tau: float) -> float:
        s = ts - tau
        p = np.stack([np.stack([np.interp(s, grid, pred[:, m, a]) for a in range(2)], 1) for m in range(len(local))], 1)
        r = obs - p
        with np.errstate(invalid="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # a corner no frame saw has no offset: 0
            mu = np.nan_to_num(np.nanmean(r, 0))
        return float(np.nansum((r - mu) ** 2))

    taus = np.arange(span[0], span[1] + GRID / 2, GRID)
    c = np.array([cost(x) for x in taus])

    def vertex(x: np.ndarray, y: np.ndarray) -> tuple[int, float]:
        k = int(np.argmin(y))
        v = parabola_vertex(y, k)
        if v is None:
            raise NoMinimum(
                f"no minimum of the fit at τ = {x[k]:g} s inside [{span[0]:g}, {span[1]:g}] s: check the clocks and the motion"
            )
        return k, v

    i, _ = vertex(taus, c)
    fine = np.arange(taus[i - 1], taus[i + 1] + 1e-9, GRID / 8)
    cf = np.array([cost(x) for x in fine])
    j, v = vertex(fine, cf)
    a, b, d = cf[j - 1], cf[j], cf[j + 1]
    h = fine[1] - fine[0]
    tau = fine[j] + h * v
    curv = (a - 2 * b + d) / h**2  # d²cost/dτ²
    sigma2 = b / max(
        n_seen - m_seen * 2 - 1, 1
    )  # residual variance, px² (per coordinate seen, less the offsets taken out)
    return {
        "tau": float(tau),
        "sd": float(np.sqrt(2 * sigma2 / curv)),
        "rms_px": float(np.sqrt(sigma2)),
        "frames": len(ts),
    }
