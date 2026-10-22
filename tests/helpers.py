"""Light test helpers (no plant, no host.live): bit-for-bit array equality, a tilt about x or y, and a bounded wait."""

import math
import time

import numpy as np


def bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


def tilt(a_deg: float, axis=0) -> np.ndarray:
    a = math.radians(a_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]]) if axis == 0 else np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def wait_for(cond, timeout: float = 30.0) -> bool:
    """Whether `cond` holds within `timeout` s (monotonic), polled every 10 ms: a test that waits fails, it does not hang."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False
