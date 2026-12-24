"""rtcore's own engine between the host's law and the drives (review-scripts/rtbridge: `cargo build --release` there first)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

BIN = Path(__file__).resolve().parent / "rtbridge" / "target" / "release" / "rtbridge"


class Engine:
    def __init__(self, home, pivot, cap_deg: float):
        self.p = subprocess.Popen([str(BIN)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._say([*map(float, home[:3]), *map(float, pivot), float(cap_deg)])
        self.exits = 0

    def _say(self, x) -> None:
        self.p.stdin.write(" ".join(repr(float(v)) for v in x) + "\n")
        self.p.stdin.flush()

    def step(self, target, fresh: bool) -> np.ndarray:
        """The pose the engine commands this 800 Hz tick; `fresh`: the target is the host's new one."""
        self._say([1.0 if fresh else 0.0, *target])
        out = self.p.stdout.readline().split()
        if len(out) != 7:
            raise RuntimeError("rtbridge ended (its stderr says why)")
        self.exits = int(out[6])
        return np.array([float(x) for x in out[:6]])

    def __del__(self):
        self.p.kill()
