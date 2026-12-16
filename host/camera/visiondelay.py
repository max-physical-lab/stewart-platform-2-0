"""The camera's time offset τ (exposure → host arrival, s), estimated from the motion the camera saw: no flash, no LED.

For offline analysis (host/analysis/camtrack.py): the hub's τ is the lamp's (ident/camlatency.py). The other estimator from motion, on the marker
pixels, is ident/latency.py (the two agree on the sim run: tests/test_tau_estimators.py).

A streamed camera row gives the crank angles at its exposure, θ_cam = q_true(t_recv − τ) + noise, and the encoders give q_read(t) on the
same host clock (host/link/readhist.py), q_read = q_true + the zero's error (a constant per leg). So for the right τ, θ_cam − q_read(t_recv − τ)
is a constant per leg; for a wrong τ it changes with the motion. The estimate is the least-squares τ: on a grid, each leg's mean removed
(the constant), Σ r² minimised, refined by a parabola through the minimum. Its 1σ from the curvature of the sum of squares:
Var(τ̂) = 2σ²/SSE'', σ² = SSE/dof (the same least squares: a white-noise, bias-free reading is the assumption, checked by the residual).

Identifiability: a constant-velocity motion makes a shift of τ equal to a constant per-leg bias, which the mean absorbs; the estimate is
then nothing (Li & Mourikis 2014: the camera-IMU time offset is unobservable in constant-velocity motion). So the rows must show the encoder
velocity changing: `excitation` is the rms of its deviation from the mean (rad/s), and below MIN_EXCITE the estimate is refused.

Method: time-offset estimation by least squares / cross-correlation of kinematic signals (the offline form of Li & Mourikis 2014, Furgale
2013). The camera's angle is itself the estimate of the true crank angle (the board judge: judged read + its error), so no model of the
exposure is needed beyond τ.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from core.peak import parabola_vertex

LO, HI, STEP = (
    -0.02,
    0.15,
    2e-4,
)  # s: the grid (the arrival is never before its exposure: τ ≥ 0 in practice; the grid allows a little less)
MIN_ROWS = 30  # rows (each with every leg's reading) for an estimate
MIN_EXCITE = 0.05  # rad/s rms: the encoders' velocity must change this much over the rows (constant velocity: τ is not observable)
MAX_RMS = math.radians(
    1.0
)  # rad: above this, one delay does not explain the rows (good fits left 0.1-0.46°; one at 4.2° was 48 ms off, #1056)


@dataclass(frozen=True)
class Lag:
    ok: bool
    why: str | None
    tau: float = math.nan  # s: the exposure is this long before the host's arrival of the frame
    sd: float = math.nan  # s, 1σ (from the curvature of the sum of squares)
    rms_rad: float = (
        math.nan
    )  # the residual's rms after each leg's constant (rad): the model's noise and the motion's fit
    excitation: float = math.nan  # rad/s rms of the encoder velocity's deviation from its mean over the rows
    n: int = 0  # rows used
    grid_min: float = math.nan  # s: the grid's minimum, the parabola's start (edge: refused)

    def as_dict(self) -> dict:
        return {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in self.__dict__.items()}


def estimate(
    t_recv,
    theta,
    read_at: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]],
    lo: float = LO,
    hi: float = HI,
    step: float = STEP,
) -> Lag:
    """τ from the rows: t_recv (N,) host s, theta (N, legs) rad the camera's crank angles, read_at(ts) -> (q, v) the encoders' history
    (host/link/readhist.py ReadHistory.at): NaN where it has no trusted pair. Rows the encoders cannot cover at every grid τ are dropped."""
    t_recv, theta = np.asarray(t_recv, float).reshape(-1), np.asarray(theta, float)
    grid = np.arange(lo, hi + step / 2, step)
    Q, V = [], []
    for tau in grid:
        q, v = read_at(t_recv - tau)
        Q.append(q)
        V.append(v)
    Q, V = np.asarray(Q), np.asarray(V)  # (G, N, legs)
    ok_rows = np.isfinite(Q).all(axis=(0, 2)) & np.isfinite(theta).all(axis=1)
    n = int(ok_rows.sum())
    if n < MIN_ROWS:
        return Lag(
            False,
            f"{n} rows the encoders cover at every τ (need {MIN_ROWS}): the cranks must move while the camera watches",
            n=n,
        )
    Q, V, th = Q[:, ok_rows], V[:, ok_rows], theta[ok_rows]
    dv = V.mean(axis=0)  # (N, legs): the encoders' velocity over the rows (τ barely moves it)
    dv = dv - dv.mean(axis=0, keepdims=True)
    excitation = float(np.sqrt(np.mean(dv**2)))
    if excitation < MIN_EXCITE:  # first: a constant velocity leaves the sum of squares flat, with no minimum to find
        return Lag(
            False,
            f"encoder velocity barely changes ({excitation:.3f} rad/s rms): τ is not observable at constant velocity; "
            "move the cranks with an accelerating motion",
            excitation=excitation,
            n=n,
        )
    R = th[None] - Q
    R = R - R.mean(axis=1, keepdims=True)  # each leg's constant, at each τ
    sse = (R**2).sum(axis=(1, 2))
    k = int(np.argmin(sse))
    v = parabola_vertex(sse, k)
    if v is None:
        edge = k == 0 or k == len(grid) - 1
        why = (
            f"the best τ is at the edge of [{lo:g}, {hi:g}] s: widen the grid or check the clocks"
            if edge
            else "the sum of squares has no minimum here"
        )
        return Lag(False, why, n=n, grid_min=float(grid[k]), excitation=excitation)
    tau = float(grid[k] + step * v)
    curv = (sse[k - 1] - 2 * sse[k] + sse[k + 1]) / step**2  # d²SSE/dτ²
    dof = n * Q.shape[2] - Q.shape[2] - 1  # rows × legs, less each leg's constant and τ
    s2 = float(sse[k]) / max(dof, 1)
    sd = math.sqrt(2 * s2 / curv)
    rms = float(np.sqrt(sse[k] / (n * Q.shape[2])))
    if rms > MAX_RMS:  # (the 1σ above assumes white noise: it says nothing about a residual that large)
        why = f"the rows do not fit one delay ({math.degrees(rms):.2f}° rms left, at most {math.degrees(MAX_RMS):g}°): check the board and the zeros"
        return Lag(False, why, rms_rad=rms, excitation=excitation, n=n, grid_min=float(grid[k]))
    return Lag(True, None, tau=tau, sd=sd, rms_rad=rms, excitation=excitation, n=n, grid_min=float(grid[k]))
