"""How far a way goes, by direct call (no plate, no ball): `plan()` from a ball at `p0` rolling outward at `v0` under the acceleration `a0`, target
the middle, with the branch's own limits for the bench's tennis ball. `fair`: both axes at 1/sqrt2 of the limits (rvbench.plan_fair).

    uv run python review-scripts/wayreach.py"""

import math
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import numpy as np

from rvbench import _plan_own, plan_fair, plan_line

A, J, V = 0.5 * 2288.7, 0.4 * 4699.0, 1000.0  # ControlSpec.plan x a_cap, .plan_jerk x w_cap, .plan_v (tennis, bound to this rig's crank)


def peak(plan, p0, v0, a0, target=(0.0, 0.0), k=(1.0, 1.0)):
    w = plan(np.array(p0, float), np.array(v0, float), np.array(a0, float), np.array(target, float), A * k[0], J * k[1], V)
    if w is None:
        return None
    r = [float(np.hypot(*w.at(t)[0])) for t in np.linspace(0, w.duration, 80)]
    return round(max(r)), round(w.duration, 2)


if __name__ == "__main__":
    print("limits: a %.0f mm/s2, j %.0f mm/s3" % (A, J))
    print("ball at the middle, rolling out at v0 along x (level): peak radius mm, duration s")
    for v0 in (50, 100, 150, 200, 250, 300, 400):
        print(v0, "fair", peak(plan_fair, (0, 0), (v0, 0), (0, 0)), "own", peak(_plan_own, (0, 0), (v0, 0), (0, 0)), "fair, whole rate", peak(plan_fair, (0, 0), (v0, 0), (0, 0), k=(2, 2.5)), "45deg fair", peak(plan_fair, (0, 0), (v0 / math.sqrt(2),) * 2, (0, 0)))
    print("ball at rest, `a0` (tilt + bias) along x and target the middle: peak radius mm, duration s")
    for a0 in (200, 400, 600, 800, 1000, 1500, 2000, 2288):
        print(a0, *(f"from {p0[0]}: fair {peak(plan_fair, p0, (0, 0), (a0, 0))} whole rate {peak(plan_fair, p0, (0, 0), (a0, 0), k=(2, 2.5))}" for p0 in ((0, 0), (-60, 0))))
    real = (-73, -3), (15, 6), (613, -298)  # REAL trial n at 27.89 s (issue 1911), with that ball's limits
    lim = (0.5 * 2113.8 / A, 0.4 * 5078 / J)
    print("REAL trial n's start: own", peak(_plan_own, *real, k=lim), "fair", peak(plan_fair, *real, k=lim), "line", peak(plan_line, *real, k=lim))
    print("the line way, target the middle, ball at rest `p0` out with `a0` toward it: how far past the middle it goes (mm)")
    for p0 in (20, 40, 60, 80):
        print(p0, {a0: round(max(-float(w.at(t)[0][0]) for t in np.linspace(0, w.duration, 200))) for a0 in (400, 600, 800, 1000, 1500, 2000) if (w := plan_line(np.array([p0, 0.0]), np.zeros(2), np.array([-a0, 0.0]), np.zeros(2), A, J, V))})
    print("the pattern: the ball on its way out (planned at rest in the middle) when the target comes back `out` s later; the least extra")
    print("acceleration (mm/s2) in the start the return is planned from, over 24 directions, that takes that way to 125 mm; extra speed (mm/s) alike")
    dirs = [np.array([math.cos(a), math.sin(a)]) for a in np.linspace(0, 2 * math.pi, 24, endpoint=False)]
    for R in (40, 60, 80, 100):
        for out in (0.6, 1.2):
            w = plan_fair(np.zeros(2), np.zeros(2), np.zeros(2), np.array([R, 0.0]), A, J, V)
            p, v, a = w.at(out)[:3]
            least = {}
            for what in ("a", "v"):
                for x in range(10, 1500, 10):
                    if any((q := peak(plan_fair, p, v + (what == "v") * x * d, a + (what == "a") * x * d)) is not None and q[0] >= 125 for d in dirs):
                        least[what] = x
                        break
            print(f"R {R} out {out}: at {p[0]:.0f} mm, {v[0]:.0f} mm/s, {a[0]:.0f} mm/s2; extra acceleration {least['a']}, extra speed {least['v']}")
