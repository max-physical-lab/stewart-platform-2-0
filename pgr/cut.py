"""A test stopped (Balance.end) on a run-up: how far the ball goes after it, for a ball that rolls freely, one friction holds and one a hand holds until the
end. The way that `_planned` makes then goes on from the run-up's own speed. cut.py"""
import numpy as np
from bench import B, RAIL
print("rail at 120 mm; per cell: farthest mm (top mm/s) [speed the next way starts with, the ball's own then]")
for name, hold, hand in (("free", 0, False), ("friction 600", 600, False), ("friction 900", 900, False), ("friction 1200", 1200, False), ("friction 1240", 1240, False), ("hand", 0, True)):
    for test in ("H1", "H3", "H4", "H5", "H6"):
        row = []
        for s in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0):
            b = B(late=0.04); b.to_run_up(test, 1); b.hold, b.hand = hold, hand
            b.run(s, lambda: not getattr(b.law.way, "thrown", False))
            if not getattr(b.law.way, "thrown", False): row.append("(let go)"); continue
            t0, own = b.t, float(np.hypot(*b.v)); b.bal.end(); b.step(); w = b.law.way
            v0 = 0.0 if w is None else float(np.hypot(*w.at(0.0)[1]))
            b.run(0.05); b.hand = False; b.run(3.0)
            r = b.arr; r = r[r[:, 0] >= t0]; far = np.hypot(r[:, 1], r[:, 2]).max()
            row.append(f"{far:.0f}{' RAIL' if far >= RAIL else ''} ({np.hypot(r[:, 3], r[:, 4]).max():.0f}) [{v0:.0f},{own:.0f}]")
        print(f"{name:14s} {test} | " + " | ".join(row), flush=True)
