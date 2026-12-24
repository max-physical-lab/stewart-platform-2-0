"""The ball filter alone (control/estimator.py BallKF, no law, no plate), fed frames that are missing, doubled, late or out of order: a ball that rolls
under a known, changing acceleration the filter is told (ticks at 800 Hz), frames every 1/120 s read 12 ms after their exposure, 0.5 mm noise.
Prints the RMS error (after 0.5 s) of position, velocity and bias, over `N` seeds; then the bias of a ball that is held still under a tilt.

    uv run python review-scripts/filterprobe.py"""

import math
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]

import numpy as np

from control.estimator import BallKF

DT, N, T = 1 / 800, 10, 4.0


def acc(t):
    return np.array([600 * math.sin(4 * t), 400 * math.cos(5 * t)])


def run(seed: int, how: str, noise=0.5):
    rng = np.random.default_rng(seed)
    kf = BallKF(0.55)
    p, v, b = np.zeros(2), np.zeros(2), np.array([80.0, -60.0])  # b: a level error the filter must find
    queue, err, k = [], [], 0
    for i in range(round(T / DT)):
        t = i * DT
        if i % 7 == 0:  # a frame every 8.75 ms
            k += 1
            z = p + rng.normal(0, noise, 2)
            late = 0.012
            if how == "one in 5 missing" and k % 5 == 0:
                pass
            else:
                if how == "one in 5 comes 20 ms later (after newer ones)" and k % 5 == 0:
                    late += 0.02
                queue.append((t + late, t, z))
                if how == "each twice":
                    queue.append((t + late, t, z))
        for q in sorted([q for q in queue if q[0] <= t + 1e-9], key=lambda q: q[0]):
            kf.correct(q[1], q[2])
            queue.remove(q)
        if kf.x is not None and t > 0.5:
            s = kf.state()
            err.append((*(s["pos"] - p), *(s["vel"] - v), *(s["bias"] - b)))
        a = acc(t)
        kf.predict(t + DT, a)
        p, v = p + v * DT + (a + b) * DT**2 / 2, v + (a + b) * DT
    e = np.array(err)
    return [math.sqrt((e[:, j : j + 2] ** 2).sum(1).mean()) for j in (0, 2, 4)]


def held(a=1000.0, hold=1.0):
    """The bias of a ball held still while the plate leans by `a`, and how long it takes to fall below a tenth of it once the ball is free."""
    kf, p, v, out = BallKF(0.55), 0.0, 0.0, []
    for i in range(round((hold + 1.5) / DT)):
        t = i * DT
        free = t >= hold
        if i % 7 == 0:
            kf.correct(t, np.array([p, 0.0]))
        out.append((t, kf.state()["bias"][0] if kf.x is not None else 0.0))
        kf.predict(t + DT, np.array([a, 0.0]))
        if free:
            p, v = p + v * DT + a * DT**2 / 2, v + a * DT
    o = np.array(out)
    end = o[np.searchsorted(o[:, 0], hold), 1]
    t63 = o[np.flatnonzero(o[:, 1] <= -0.63 * a)[0], 0]
    after = o[o[:, 0] >= hold]
    gone = after[np.flatnonzero(np.abs(after[:, 1]) < 0.1 * a)[0], 0] - hold
    return round(end), round(t63, 3), round(gone, 3)


if __name__ == "__main__":
    print("RMS error: position mm, velocity mm/s, bias mm/s2 (%d runs of %g s)" % (N, T))
    for how in ("as they come", "one in 5 missing", "each twice", "one in 5 comes 20 ms later (after newer ones)"):
        r = np.mean([run(s, how) for s in range(N)], 0)
        print(f"  {how:48s} {r[0]:.2f} {r[1]:.1f} {r[2]:.0f}")
    for a in (500.0, 1000.0, 2000.0):
        end, t63, gone = held(a)
        print(f"held 1 s under a tilt of {a:.0f} mm/s2: bias {end} mm/s2 at the end, 63 % of it after {t63} s; free again, below a tenth after {gone} s")
