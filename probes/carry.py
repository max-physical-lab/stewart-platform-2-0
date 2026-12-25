"""PROBE. The author's own test of a ball carried off by a hand (tests/test_ball_push.py `_run`, his plate and ball): how far, which way, how fast, how leaned."""
import math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from author_push import DT, G_MM, K, ROLL, _run

DEG = 180 / math.pi
for load in (60.0, 0.0, -60.0):
    for roll in (ROLL, 60.0, 4.0):
        for hold in (0.0, 0.1, 0.2, 0.4, 0.6, 1.0, 1.5, 3.0):
            t1 = 1.5 + hold
            p, _, a = _run(t1 + 4.0, lambda t: np.array([load, 0.0]), held=lambda t: (120.0, 0.0) if 1.0 <= t < 1.5 else 1.5 <= t < t1, roll=roll)
            k = round(t1 / DT); q = p[k:]; v = np.gradient(q, DT, axis=0); s = np.hypot(*v.T)
            tilt = lambda j: math.asin(min(abs(a[j, 0]) * (1 + K) / G_MM, 1.0)) * DEG * np.sign(a[j, 0])
            print(f"load {load:4.0f} roll {roll:4.0f} hold {hold:3.1f}: max out {q[:, 0].max():5.1f} past {-q[:, 0].min():5.1f} mm | tilt at let-go {tilt(k):6.1f} deg, most after {max(abs(tilt(j)) for j in range(k, len(a))):4.1f} | speed after 0.3 s {s[240]:4.0f} most {s.max():4.0f} | r at 4 s {np.hypot(*q[-1]):4.1f}")
