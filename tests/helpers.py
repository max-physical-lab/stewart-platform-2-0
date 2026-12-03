"""Light test helpers (no plant, no host): bit-for-bit array equality, a tilt about x or y, and a subprocess's stderr."""

import math
import subprocess

import numpy as np


def bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


def tilt(a_deg: float, axis=0) -> np.ndarray:
    a = math.radians(a_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]]) if axis == 0 else np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def stderr(p: subprocess.Popen[str]) -> str:
    assert p.stderr is not None
    return p.stderr.read()
