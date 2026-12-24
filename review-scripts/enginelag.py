"""How late the daemon's engine (review-scripts/rtbridge, or the build given) follows the law's tilts inside the certified cone: two sines of tilt
(1500 and 900 mm/s2 at 4 and 3 rad/s, 53 deg/s at most, within the law's own rate), poses on the cone, targets every tick and every 7th (114 Hz).
Beside it the engine's pose filter alone (rtbridge.Follower), with no rule but its 135 rad/s and 900 deg/s2.

    uv run python review-scripts/enginelag.py [BINARY]"""

import math
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import numpy as np

from control.ctlkernel import tilt_pose
from kin.tilt import TiltCone
from rtbridge import Engine, Follower

HOME, PIVOT, CAP = np.array([0, 0, 32.5, 0, 0, 0.0]), np.array([0.0, 0.0, 94.9]), 21.2
CONE = TiltCone(HOME, PIVOT, CAP)


def law(t: float) -> np.ndarray:
    p = np.empty(6)
    tilt_pose(1500 * math.sin(4 * t), 900 * math.sin(3 * t), 0.55, CAP, PIVOT, p)
    return CONE.place(HOME + p)


def lag_ms(follower, every: int) -> float:
    """The delay whose copy of the law's tilt lies nearest to what is commanded, over 1.5 s."""
    asked, got, last = [], [], None
    for k in range(2400):
        t = k / 800
        if k % every == 0:
            last = law(t)
        got.append(follower.step(last, k % every == 0)[3:5])
        asked.append(law(t)[3:5])
    A, G = np.array(asked), np.array(got)
    return min(range(80), key=lambda n: np.abs(A[400 : 2000 - n] - G[400 + n : 2000]).mean()) / 0.8


if __name__ == "__main__":
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    for every in (1, 7):
        e = Engine(HOME, PIVOT, CAP, binary)
        print(f"targets every {every} ticks: engine {lag_ms(e, every):.1f} ms late ({e.exits} exits), filter alone {lag_ms(Follower(HOME, 135, 900), every):.1f} ms")
