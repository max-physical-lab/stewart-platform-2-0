"""rtcore's own engine between the host's law and the drives (review-scripts/rtbridge: `cargo build --release` there first)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

BIN = Path(__file__).resolve().parent / "rtbridge" / "target" / "release" / "rtbridge"


class Follower:
    """A pose filter alone, for telling the engine's parts from each other: critically damped at `omega` rad/s, each axis's acceleration within
    `a_max` (mm/s2 x 5 for x y z, deg/s2 for the tilts; inf: a pure lag). No tube, no crank budget."""

    def __init__(self, home, omega: float, a_max: float):
        self.x, self.v, self.w = np.asarray(home, float).copy(), np.zeros(6), omega
        self.lim = np.array([5 * a_max] * 3 + [a_max] * 3)

    def step(self, target, fresh: bool, h: float = 1 / 800) -> np.ndarray:
        a = np.clip(self.w**2 * (np.asarray(target) - self.x) - 2 * self.w * self.v, -self.lim, self.lim)
        self.v = self.v + a * h
        self.x = self.x + self.v * h
        return self.x.copy()


class Engine:
    def __init__(self, home, pivot, cap_deg: float, binary: str = ""):
        self.p = subprocess.Popen([binary or str(BIN)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._say([*map(float, home[:3]), *map(float, pivot), float(cap_deg)])
        self.exits = 0

    def _say(self, x) -> None:
        self.p.stdin.write(" ".join(repr(float(v)) for v in x) + "\n")
        self.p.stdin.flush()

    def step(self, target, fresh: bool, h: float = 1 / 800) -> np.ndarray:
        """The pose the engine commands this tick, `h` s after the last; `fresh`: the target is the host's new one. (`h` is the tick's own spacing:
        the full simulator's alternate 1.2 and 1.3 ms, and a board told even steps at uneven times reads 5000 deg/s2 that nobody asked for.)"""
        self._say([1.0 if fresh else 0.0, *target, h])
        out = self.p.stdout.readline().split()
        if len(out) != 7:
            raise RuntimeError("rtbridge ended (its stderr says why)")
        self.exits = int(out[6])
        return np.array([float(x) for x in out[:6]])

    def __del__(self):
        self.p.kill()
