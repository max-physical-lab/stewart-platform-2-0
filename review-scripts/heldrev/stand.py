"""The host stands still once, or once a second, for T s, at any moment of a way to a target 40 to 90 mm off: rail runs, and how far past the target the ball goes."""
import sys, cases as c
from loop import *
GRP = dict(tennis=[f"tennis{i}" for i in range(8)] * 5, golfpp=["golf", "pingpong"] * 5, rand=[f"rand{i}" for i in range(24)] * 2)
def go(b, i, T, again):
    g = np.random.default_rng([i, 31]); r = Run(b, i, at=(g.uniform(40, 90), 0.0)); t0 = g.uniform(0.1, 1.0)
    r.stall = lambda t: t > t0 and ((t - t0) % again if again else t - t0) < T
    r.run(6.0); q = r.a(); return r.rails > 0, max(0, -q[:, 1].min())
for again in (0, 1.0):
    for T in (0.1, 0.2, 0.3, 0.5)[:4 if not again else 3]:
        s = []
        for n, balls in GRP.items():
            rr = [go(b, i, T, again) for i, b in enumerate(balls)]; p = [x[1] for x in rr]
            s.append(f"{n}: rail {sum(x[0] for x in rr)}/{len(rr)} past {np.median(p):.0f} p90 {np.percentile(p, 90):.0f} max {max(p):.0f}")
        print(f"{'new ' if NEW else 'main'} stands {T} s {'each second' if again else 'once':11s} " + " | ".join(s), flush=True)
