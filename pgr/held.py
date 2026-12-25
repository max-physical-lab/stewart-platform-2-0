"""2. A ball that is held on its run-up (friction, a hand) and comes free: how fast it goes, how far, and what the plate does after the way has ended.
held.py [old]"""
import math, sys
import numpy as np
import control.pointplan as pp
from bench import B, tilt, RAIL

OLD = not hasattr(pp, "RunUp")


def of(b, t0):
    r = b.arr[b.arr[:, 0] >= t0]
    return r, float(np.hypot(r[:, 1], r[:, 2]).max()), float(np.hypot(r[:, 3], r[:, 4]).max()), tilt(float(np.hypot(r[:, 5], r[:, 6]).max()))


print("A. friction holds it at rest under less than `hold` mm/s2 (drag 113 once it rolls): the first push only")
print("   level seed hold | tilt it goes at, held s | top speed / asked | farthest mm | tilt most deg | what came of the push")
for test in ("H1", "H2", "H4"):
    for hold in (300, 600, 900, 1100, 1200, 1300):
        rows = []
        for seed in (0, 1, 2):
            b = B()
            b.to_run_up(test, seed)
            t0, p0 = b.t, b.p.copy()
            b.hold = hold
            b.run(3.9)
            r, far, fast, most = of(b, t0)
            go = np.where(np.hypot(r[:, 1] - p0[0], r[:, 2] - p0[1]) > 1.0)[0]
            asked = float(test[1:]) * 50
            pushes = [x for x in b.told if x[0] == "push"]
            at = None if not len(go) else (round(tilt(float(np.hypot(r[go[0], 5], r[go[0], 6]))), 1), round(float(r[go[0], 0] - t0), 2))
            rows.append((at, round(fast / asked, 2), round(far), round(most, 1), f"let go {pushes[0][1] - t0:.2f}" if pushes else "no push"))
        print("  ", test, hold, "|", " ; ".join(map(str, rows)))

print("B. a hand holds the ball for `s` s from the start of the run-up, then lets it go")
for test in ("H1", "H2", "H6"):
    for s in (0.3, 0.6, 1.0, 1.5, 2.0, 2.4, 2.7, 3.0, 3.5):
        rows = []
        for seed in (0, 1, 2):
            b = B()
            b.to_run_up(test, seed)
            b.hand = True
            b.run(s)
            t0, on = b.t, b.law.way is not None
            b.hand = False
            b.run(3.0 if s < 1.0 else 2.0)
            r, far, fast, most = of(b, t0)
            rows.append(("run-up" if on else "off", f"{fast:.0f} mm/s", f"{far:.0f} mm" + (" RAIL" if far >= RAIL else ""), f"{most:.1f} deg", len([x for x in b.told if x[0] == "push"])))
        print("  ", test, s, "|", " ; ".join(map(str, rows)))

print("C. on the run-up, held by a hand for `s` s; then the end (or a target) is told, and the hand lets go `after` s later: how far the ball goes")
for do in ("end", "centre", "other"):
    for test in ("H1", "H4", "H6"):
        for s in (0.15, 0.5, 1.0):
            rows = []
            for after in (0.0, 0.2, 0.5):
                b = B()
                b.to_run_up(test, 1)
                b.hand = True
                b.run(s)
                if b.law.way is None: rows.append("way over"); continue
                if do == "end": b.bal.end()
                else: b.bal.play = None; b.law.set_target((0.0, 0.0) if do == "centre" else tuple(-0.9 * b.p))
                b.step()
                w = b.law.way
                v0 = None if w is None else float(np.hypot(*w.at(0.0)[1]))
                top = None if w is None else float(max(np.hypot(*w.at(x)[1]) for x in np.linspace(0, w.duration, 200)))
                b.run(after)
                b.hand = False
                t0 = b.t
                b.run(3.0)
                r, far, fast, most = of(b, t0)
                rows.append((f"way from {v0 and round(v0)} up to {top and round(top)} mm/s", f"ball {fast:.0f} mm/s", f"{far:.0f} mm" + (" RAIL" if far >= RAIL else ""), f"{most:.1f} deg"))
            print("  ", do, test, s, "|", " ; ".join(map(str, rows)))
