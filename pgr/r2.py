"""Round 2: something happens to the ball on its run-up, then a target or the end is told (or nothing). r2.py KIND [name of the code]
Per kind and order: cells, rail contacts, the farthest and the fastest after it, against the law's bounds. Works on the code before the branch too."""
import math, sys
import numpy as np
from bench import B, RAIL

KINDS = ("free", "friction900", "friction1240", "hand", "hidden", "side", "ahead", "uneven")
kind = sys.argv[1]
worst, count, rail, over = {}, {}, {}, 0
for test in ("H1", "H2", "H3", "H4", "H5", "H6"):
    for seed in (1,):
        for s in (0.1, 0.25, 0.45, 0.8, 2.4):
            for do in ("nothing", "end", "side", "back"):
                b = B(late=0.04, bumps=400.0 if kind == "uneven" else 0.0)
                b.to_run_up(test, seed)
                on = lambda: getattr(b.law.way, "thrown", False)
                if not on(): over += 1; continue
                p0 = b.p.copy(); u = -p0 / np.hypot(*p0); w = np.array([-u[1], u[0]])
                b.hold, b.hand = {"friction900": 900.0, "friction1240": 1240.0}.get(kind, 0.0), kind in ("hand", "hidden")
                hide = kind == "hidden"
                b.run(max(s - 0.3, 0.0) if hide else s, lambda: not on())
                if hide: b.blind = True; b.run(min(s, 0.3), lambda: not on())  # (the hand is over the ball)
                if kind == "side": b.v = b.v + 200.0 * w; b.run(0.08, lambda: not on())
                if kind == "ahead": b.v = b.v + 250.0 * u; b.run(0.05, lambda: not on())
                if not on(): over += 1; continue
                t0 = b.t
                if do == "end": b.bal.end()
                elif do != "nothing":
                    b.bal.play = None
                    b.law.set_target({"side": tuple(80.0 * w), "back": tuple(p0), "same": (0.0, 0.0)}[do])
                b.run(0.05); b.hand = b.blind = False; b.run(2.6 if do != "nothing" else 1.8)
                r = b.arr; r = r[r[:, 0] >= t0]
                far, fast = float(np.hypot(r[:, 1], r[:, 2]).max()), float(np.hypot(r[:, 3], r[:, 4]).max())
                a = r[:, 5:7]; rate = np.hypot(*np.diff(a, axis=0).T).max() * 200.0
                assert np.hypot(*a.T).max() <= b.law.a_cap * (1 + 1e-9) and rate <= b.law.w_cap * (1 + 1e-9), "over a bound"
                key = (do,); count[key] = count.get(key, 0) + 1; rail[key] = rail.get(key, 0) + (far >= RAIL)
                worst.setdefault(key, []).append((far, fast, test, seed, s))
print(f"## {kind} {' '.join(sys.argv[2:])}: run-ups over before the order {over}")
for key in count:
    rows = sorted(worst[key], reverse=True); f = max(rows, key=lambda x: x[1])
    print(f"   {key[0]:8s} cells {count[key]:3d}, rail {rail[key]:3d}; farthest " + ", ".join(f"{x[0]:.0f} mm ({x[1]:.0f} mm/s) {x[2]}/{x[3]} at {x[4]}" for x in rows[:3]) + f"; fastest {f[1]:.0f} mm/s {f[2]}/{f[3]} at {f[4]}")
