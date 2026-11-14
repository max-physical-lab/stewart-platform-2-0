"""Position-derived output-shaft kinematics from the bridge's own (hardware) timestamps.

Speed and acceleration come from a local quadratic least-squares fit over a short trailing window of every position reply, evaluated at the
window's centre (a Savitzky-Golay estimate with uneven spacing). Differencing two neighbouring replies turns the drive's ~1 ms reply-tick and
the 0.022 deg count quantum into a ripple of ~10 % of the speed; the fit averages it out for a window of delay."""
from __future__ import annotations

from collections import deque

import numpy as np


class Kinematics:
    def __init__(self, counts_per_turn: float, ratio: float, max_gap_s: float = 0.5, window_s: float = 0.06):
        self.scale = 360.0 / (counts_per_turn * ratio)
        self.max_gap_us = max_gap_s * 1e6
        self.window_us = window_s * 1e6
        self.samples: deque[tuple[int, int]] = deque()

    def reset(self):
        self.samples.clear()

    def sample(self, board_us: int, counts: int) -> tuple[float, float, float] | None:
        """Add one reply; returns (centre_board_us, velocity deg/s, acceleration deg/s^2), or None while the window is not usable."""
        if self.samples and (board_us <= self.samples[-1][0] or board_us - self.samples[-1][0] > self.max_gap_us):
            self.samples.clear()  # a repeated stamp, a step back or a long silence: no fit across it
        self.samples.append((board_us, counts))
        while board_us - self.samples[0][0] > self.window_us:
            self.samples.popleft()
        n = len(self.samples)
        if n < 6 or self.samples[-1][0] - self.samples[0][0] < 0.8 * self.window_us:
            return None
        t = np.array([s[0] for s in self.samples], dtype=float)
        centre = (t[0] + t[-1]) / 2
        x = (t - centre) / 1e6
        c2, c1, _ = np.polyfit(x, np.array([s[1] for s in self.samples], dtype=float), 2)
        return centre, float(c1) * self.scale, 2.0 * float(c2) * self.scale


def local_fit(t_s, y, window_s: float = 0.06, max_gap_s: float = 0.5):
    """Offline twin of Kinematics over arrays: (centre times, value, d/dt, d2/dt2) of y(t_s), one row per usable trailing window."""
    t_s, y = np.asarray(t_s, dtype=float), np.asarray(y, dtype=float)
    rows, lo = [], 0
    for i in range(len(t_s)):
        if i and (t_s[i] <= t_s[i - 1] or t_s[i] - t_s[i - 1] > max_gap_s):
            lo = i
        while t_s[i] - t_s[lo] > window_s:
            lo += 1
        if i - lo + 1 < 6 or t_s[i] - t_s[lo] < 0.8 * window_s:
            continue
        centre = (t_s[lo] + t_s[i]) / 2
        c2, c1, c0 = np.polyfit(t_s[lo:i + 1] - centre, y[lo:i + 1], 2)
        rows.append((centre, c0, c1, 2 * c2))
    return np.array(rows).reshape(-1, 4).T
