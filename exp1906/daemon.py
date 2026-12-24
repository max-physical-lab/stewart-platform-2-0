"""The daemon's stream path (tube with the balance's region, pose filter, crank check) for Python, on the rig of rtcore/testdata/balance_stream.json,
with the filter's budget as an arm:

    now    the product: a crank acceleration of min(3600, a_cap_at(40)) = 2254 deg/s², estimated with the fixed gain sum 2.6 per tilt axis
    gain   the same budget, estimated with the gain of a tilt about the ball's pivot (1.25; it is 0.9–1.4 over the cone), and no bound of 900 deg/s²
           on each tilt axis of its own
    budget the budget 4398 deg/s² without the 0.624–25 ms spacing penalty, estimated with the fixed gain sum
    true   both: gain and budget

Build first: cargo build --release --manifest-path exp1906/Cargo.toml"""

import ctypes
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RIG = HERE.parent / "rtcore/testdata/balance_stream.json"
DOC = json.loads(RIG.read_text())
HOME, PIVOT, CAP = np.array([*DOC["home"], 0, 0, 0], float), np.array(DOC["pivot"], float), float(DOC["cap_deg"])
L = ctypes.CDLL(str(HERE / "target/release" / ("libexp1906.dylib" if sys.platform == "darwin" else "libexp1906.so")))
L.dl_new.restype = ctypes.c_void_p
L.dl_new.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p]
L.dl_step.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double, ctypes.c_void_p]
L.dl_free.argtypes = [ctypes.c_void_p]
L.dl_knobs.argtypes = [ctypes.c_void_p]
N = float("nan")
# acceleration bound mm|deg/s² (lin, ang), gain sum (lin, tilt, yaw), budget deg/s², no spacing penalty, omega, no stop envelope; nan: the product's
ARMS = {
    "now": [N] * 9,
    "gain": [N, 1e9, N, 1.25, N, N, N, N, N],
    "budget": [N, N, N, N, N, 4398.0, 1.0, N, N],
    "true": [N, 1e9, N, 1.25, N, 4398.0, 1.0, N, N],
}


class Daemon:
    """One stream from the pose `x0`: `step(target, dt)` gives the pose commanded, `reading` the guard's crank acceleration (deg/s²) of that tick."""

    def __init__(self, arm: str, x0):
        k = np.array(ARMS[arm], float)
        L.dl_knobs(k.ctypes.data)
        x0, region = np.array(x0, float), np.array([*HOME[:3], *PIVOT, CAP])
        self._d, self.out = L.dl_new(str(RIG).encode(), x0.ctypes.data, region.ctypes.data), np.zeros(12)

    def step(self, target, dt: float) -> np.ndarray:
        t = np.ascontiguousarray(target, float)
        L.dl_step(self._d, t.ctypes.data, dt, self.out.ctypes.data)
        return self.out[:6].copy()

    @property
    def reading(self) -> float:
        return float(self.out[6])

    def counts(self) -> dict:
        return {k: int(self.out[i]) for k, i in (("cut", 7), ("exits", 8), ("failed", 10), ("past", 11))}

    def close(self) -> None:
        L.dl_free(self._d)
