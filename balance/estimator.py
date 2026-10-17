"""The ball's state now, from frames that arrive late: a Kalman filter.

Per plate axis, state [p mm, v mm/s, b mm/s²]: position and velocity on the
plate and a slowly drifting acceleration bias b (a mis-leveled home, rolling
resistance, anything the input model misses), driven by the acceleration
the host's own command implies,
    a = g_plate,tangential(command)/(1 + k)
(a ball rolling without slip; the plate's own motion is neglected: the
balancer turns the plate about the point where its rotation leaves the ball
alone, balance/control.py).
Both axes share one covariance: same model, same measurement.

Frames come `latency` s after their exposure. The filter keeps its history
over the last HISTORY s of host ticks; a frame rewinds to its exposure time,
updates there, and replays the stored inputs back to now. So the estimate
the controller reads is for this instant, not for the frame's.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from .kin import pose_rotation

G_MM = 9810.0  # mm/s²
HISTORY = 0.15  # s of ticks kept (> the camera latency)


@dataclass(frozen=True)
class KFSpec:
    meas_mm: float = 0.5  # position noise per axis: pixels + the host's pose belief
    accel: float = 300.0  # mm/s^1.5 (√PSD), unmodeled white acceleration: velocity σ grows 300 mm/s per √s
    bias_walk: float = 50.0  # mm/s² per √s, how fast the bias may drift
    v0: float = 500.0  # mm/s, initial velocity uncertainty
    b0: float = 300.0  # mm/s², initial bias uncertainty (~2.4° of level error)


def ball_accel(pose, k: float) -> np.ndarray:
    """Plate-frame (x, y) acceleration (mm/s²) of a ball rolling on a plate held at `pose`."""
    g = pose_rotation(*pose[3:]).T @ np.array([0.0, 0, -G_MM])
    return g[:2] / (1 + k)


class BallKF:
    def __init__(self, k: float, spec: KFSpec = KFSpec()):
        self.k, self.spec = k, spec
        self.x: np.ndarray | None = None  # (2 axes, 3 states)
        self.P = np.zeros((3, 3))
        self.t = 0.0
        self.hist: deque = deque()  # (t, x, P, a over the step that starts at t)
        self.seen = -np.inf  # exposure time of the last frame with the ball

    def _fq(self, dt: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        s = self.spec
        F = np.array([[1, dt, dt * dt / 2], [0, 1, dt], [0, 0, 1]])
        g = np.array([dt * dt / 2, dt, 0])
        Q = s.accel ** 2 * np.outer(g, g) / dt + np.diag([0, 0, s.bias_walk ** 2 * dt])
        return F, g, Q

    def _step(self, x, P, a, dt):
        F, g, Q = self._fq(dt)
        return x @ F.T + np.outer(a, g), F @ P @ F.T + Q

    def predict(self, t: float, a: np.ndarray) -> None:
        """Advance to t with the input acceleration `a` (2,) held since self.t.
        Before the first frame only the inputs are kept (x is None)."""
        if t < self.t - 1e-12:
            raise ValueError(f"predict to {t} s: the filter is already at {self.t} s")
        if t > self.t:
            self.hist.append((self.t, None if self.x is None else self.x.copy(),
                              None if self.x is None else self.P.copy(), a.copy()))
            if self.x is not None:
                self.x, self.P = self._step(self.x, self.P, a, t - self.t)
            while self.hist and self.hist[0][0] < t - HISTORY:
                self.hist.popleft()
        self.t = t

    def correct(self, t_meas: float, xy: np.ndarray) -> None:
        """A frame exposed at t_meas (<= self.t) saw the ball at xy (mm)."""
        if t_meas > self.t + 1e-12:
            raise ValueError(f"frame at {t_meas} s is ahead of the filter ({self.t} s): predict first")
        s = self.spec
        hist = list(self.hist)
        i = max((j for j, h in enumerate(hist) if h[0] <= t_meas), default=None)
        if i is None and self.x is not None:  # older than the history: too late to use
            return
        self.seen = max(self.seen, t_meas)
        a = hist[i][3] if i is not None else np.zeros(2)
        if self.x is None or hist[i][1] is None:  # the first frame: start at its exposure
            x = np.column_stack([xy, np.zeros(2), np.zeros(2)])
            P = np.diag([s.meas_mm ** 2, s.v0 ** 2, s.b0 ** 2])
        else:
            t0, x, P, _ = hist[i]
            x, P = self._step(x, P, a, t_meas - t0) if t_meas > t0 else (x, P)
            K = P[:, 0] / (P[0, 0] + s.meas_mm ** 2)
            x = x + np.outer(xy - x[:, 0], K)
            P = P - np.outer(K, P[0, :])
        # keep the corrected state as its own entry, then replay to now
        later = hist[i + 1:] if i is not None else hist
        new = (hist[:i + 1] if i is not None else []) + [(t_meas, x.copy(), P.copy(), a)]
        seq = [(t_meas, a)] + [(h[0], h[3]) for h in later]
        ends = [h[0] for h in later] + [self.t]
        for j, ((tj, aj), t_end) in enumerate(zip(seq, ends)):
            if j:
                new.append((tj, x.copy(), P.copy(), aj))
            if t_end > tj:
                x, P = self._step(x, P, aj, t_end - tj)
        self.x, self.P, self.hist = x, P, deque(new)

    def state(self) -> dict:
        """Now: position, velocity (mm, mm/s; (2,)), bias (mm/s²), 1σ position."""
        if self.x is None:
            return {"ok": False}
        return {"ok": True, "pos": self.x[:, 0].copy(), "vel": self.x[:, 1].copy(),
                "bias": self.x[:, 2].copy(), "sigma": float(np.sqrt(self.P[0, 0])), "seen": self.seen}
