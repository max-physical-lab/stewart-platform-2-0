"""The ball's acceleration gain G from what the camera sees, online: no ball named, no calibration (#1087).

A ball rolling on the plate accelerates G·g_t (g_t the gravity along the plate at the pose the host expects; G = 1/(1 + k) for a ball rolling without
slip, less where the ball and plate lose more, REAL ping-pong 0.47–0.60 against its shell's 0.60, #788). The law and the filter are built on one G; a
wrong one is a wrong loop gain (REAL 12-14: G believed 0.645, measured 0.51, overshoot 17 mm against 6).

Per window of WIN s the ball's path is x = x0 + v0·t + b·t²/2 + G·∬g_t (Agent4's fit, side-session notes 788-steps): x0, v0 and the bias b (a level
error, a slow push) are projected out, so G is read from how the path bends with the tilt's changes alone. The windows pool, both axes into one G (a ball
is round), with a memory of MEMORY s, onto a prior at the believed ball's G whose weight is the noise over PRIOR_SD²: one window that moved the ball and the
plate outweighs it, a quiet one does not (control/estimator.py KFSpec.gain_sd: the prior's 1σ; 0: G stays the believed ball's). Only windows where the ball rolled at least MOVE_MM and the tilt changed at least ACT deg count: a ball at rest
on its stiction (#985) is not rolling, and its path says nothing of G.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from core.units import G_MM

WIN = 0.4  # s, one window (Agent4's)
MAX_GAP = 0.04  # s: a window with a longer gap between frames is dropped (the fit's)
MIN_FRAMES = 20  # in a window (the REAL camera gives ~48 in WIN)
MOVE_MM = 8.0  # mm, the ball's least travel in a window (the fit's)
ACT = G_MM * math.sin(math.radians(1.0))  # mm/s², the least change of g_t in a window (the fit's 1°)
MEMORY = 8.0  # s, the pooled windows' memory: a ball changed under the law is read anew within it
G_LO, G_HI = 0.3, 0.8  # what G is held within (a solid sphere without slip is 0.714)


class GainEst:
    def __init__(self, g0: float, prior_sd: float, noise_mm2: float = 1.0):
        """`g0`: the believed ball's G (the prior's mean), `prior_sd` its 1σ (> 0); `noise_mm2`: a frame's position variance (mm²), the
        prior's weight's scale (prior_sd 0.1: one moving window of ~4 mm² of ∬g_t per frame outweighs it)."""
        if not prior_sd > 0:
            raise ValueError(f"prior_sd {prior_sd!r}: want > 0")
        self.g0, self.sd = float(g0), float(prior_sd)
        self.noise = float(noise_mm2)
        self.reset()

    def reset(self) -> None:
        """A new ball: forget what was read, back to the prior."""
        self.num = self.den = 0.0
        self.windows = 0  # that counted
        self.inputs: deque = deque()  # (t_end, g_t (2,)): g_t held over (the previous t_end, t_end]
        self.frames: list = []  # (t, xy) of the window under way
        self.t_in = -math.inf  # the last input's end

    @property
    def G(self) -> float:
        d0 = self.noise / self.sd**2
        return min(max((self.num + d0 * self.g0) / (self.den + d0), G_LO), G_HI)

    def input(self, t: float, g_t: np.ndarray) -> None:
        """g_t (2,) mm/s², the gravity along the plate (control/estimator.py ball_accel at k = 0), held up to host time t."""
        if t > self.t_in:
            self.inputs.append((float(t), np.asarray(g_t, float).copy()))
            self.t_in = float(t)
            horizon = (self.frames[0][0] if self.frames else t) - 2 * WIN
            while len(self.inputs) > 1 and self.inputs[1][0] < horizon:
                self.inputs.popleft()

    def frame(self, t: float, xy: np.ndarray) -> bool:
        """A frame the gate took, exposed at t (mm on the plate). True when a window closed and G was read anew."""
        fr = self.frames
        if fr and (t - fr[-1][0] > MAX_GAP or t <= fr[-1][0]):
            fr.clear()
        fr.append((float(t), np.asarray(xy, float).copy()))
        if fr[-1][0] - fr[0][0] < WIN:
            return False
        win, self.frames = fr, [fr[-1]]
        return self._window(win)

    def _window(self, win: list) -> bool:
        t = np.array([w[0] for w in win])
        xy = np.array([w[1] for w in win])
        if len(t) < MIN_FRAMES or t[-1] > self.t_in or np.ptp(xy, 0).max() < MOVE_MM:
            return False
        S, act = _double_integral(self.inputs, t)
        if S is None or act < ACT:
            return False
        tm = t - t[0]
        Q = np.linalg.qr(np.stack([np.ones_like(tm), tm, tm * tm / 2], 1))[0]
        A = S - Q @ (Q.T @ S)
        R = xy - Q @ (Q.T @ xy)
        lam = math.exp(-WIN / MEMORY)
        self.num = lam * self.num + float(np.sum(A * R))
        self.den = lam * self.den + float(np.sum(A * A))
        self.windows += 1
        return True


def _double_integral(inputs: deque, t: np.ndarray) -> tuple[np.ndarray | None, float]:
    """∬ g_t from t[0] to each t (mm, (n, 2)) with g_t held piecewise as `inputs` say, and the spread of g_t over the window (mm/s²);
    (None, 0) when the inputs do not cover the window."""
    ends = np.array([e for e, _ in inputs])
    if len(ends) < 2 or ends[0] > t[0]:
        return None, 0.0
    g = np.array([v for _, v in inputs])
    starts = np.r_[-np.inf, ends[:-1]]
    i0 = int(np.searchsorted(ends, t[0], side="left"))  # the segment holding t[0]: starts[i0] < t[0] <= ends[i0]
    i1 = int(np.searchsorted(ends, t[-1], side="left"))
    seg_t0 = np.maximum(starts[i0 : i1 + 1], t[0])
    gs = g[i0 : i1 + 1]
    h = np.diff(np.r_[seg_t0, t[-1]])
    v = np.r_[np.zeros((1, 2)), np.cumsum(gs * h[:, None], 0)[:-1]]  # velocity at each segment's start
    p = np.r_[np.zeros((1, 2)), np.cumsum(v[:-1] * h[:-1, None] + gs[:-1] * (h[:-1, None] ** 2) / 2, 0)]
    j = np.clip(np.searchsorted(seg_t0, t, side="right") - 1, 0, len(seg_t0) - 1)
    d = (t - seg_t0[j])[:, None]
    S = p[j] + v[j] * d + gs[j] * d * d / 2
    return S, float(np.ptp(gs, 0).max())
