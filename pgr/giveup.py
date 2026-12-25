"""A ball that does not go on its run-up until the law gives up (a hand; friction): the tilt told and the ball around the give-up. giveup.py"""
import numpy as np
from bench import B, tilt, RAIL
print("held by a hand from the start of the run-up; let go `after` s after the way is over. cone 12 deg")
for test in ("H1", "H2", "H4", "H6"):
    for after in (0.0, 0.1, 0.3, 1.0):
        out = []
        for seed in (0, 1, 2):
            b = B(); b.to_run_up(test, seed); b.hand = True; t0 = b.t
            b.run(4.0, lambda: b.law.way is None)
            at, t1 = tilt(float(np.hypot(*b.law.a))), b.t
            b.run(after); b.hand = False; b.run(2.5)
            r = b.arr; r = r[r[:, 0] >= t1]
            goal = [x for x in b.told if x[0] == "to" and x[1] > t1]
            stop = goal[0][1] if goal else 1e9
            r = r[r[:, 0] < stop]
            far, u = float(np.hypot(r[:, 1], r[:, 2]).max()), None
            start = r[0, 1:3] / np.hypot(*r[0, 1:3])
            over = float((-(r[:, 1:3] @ start)).max())
            out.append(f"way over after {t1 - t0:.2f} s at {at:.1f} deg, then up to {tilt(float(np.hypot(r[:, 5], r[:, 6]).max())):.1f} deg; ball {np.hypot(r[:, 3], r[:, 4]).max():.0f} mm/s, {over:.0f} mm past the centre" + (" RAIL" if over >= RAIL else ""))
        print("  ", test, after, "|", "\n              | ".join(out))
