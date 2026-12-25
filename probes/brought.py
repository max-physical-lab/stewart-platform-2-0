"""brought.py BALLS N : a ball that a hand brings onto the plate, from 90 mm out to within 15 mm of its target in 1 s, trembling 2 mm at 4 to 7 Hz all the time, holds 0 to 3 s and lets go."""
import sys, os, math
for d in ("labtz", "rev"): sys.path.insert(0, os.path.join(os.getcwd(), d))
sys.path.insert(0, os.getcwd())
from multiprocessing import get_context
def one(a):
    import numpy as np
    from loop import Run
    from hops import Hops
    b, i, hold, lean = a; g = np.random.default_rng([i, int(hold * 10), 73]); w = g.uniform(0, 2 * math.pi); e = np.array([math.cos(w), math.sin(w)])
    l = 6327.0 * math.sin(math.radians(2.1)) * lean * e; to = g.uniform(-10, 10, 2); f, ph = g.uniform(4, 7, 2), g.uniform(0, 6.28, 2)
    r = Run(b, i, at=tuple(90 * e), lean=(l[0], l[1]), noise=0.0); h = Hops(i); r.see = lambda t, xy, n: [(t, h(xy))]; T = 1.0 + hold
    def held(t):
        if t < T:
            u = min(t, 1.0); u = u * u * (3 - 2 * u); r.x[:2] = 90 * e * (1 - u) + to * u + 2.0 * np.sin(2 * math.pi * f * t + ph); return True
        return False
    r.held = held; r.run(T); q = float(np.hypot(*r.law.a)); s = r.kf.state(); r.x[16] = 0.0; r.run(7.0)
    z = r.a(); m = z[:, 0] > T; off = np.hypot(z[m, 1], z[m, 2]); w10 = np.flatnonzero(off > 10)
    return a, r.rails > 0, float(off.max()), q, s.get("drag", math.nan), float(off[-1]), None if off[-1] > 10 else float(z[m, 0][w10[-1]] - T) if len(w10) else 0.0
if __name__ == "__main__":
    import numpy as np
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 16
    K = dict(tennis=[f"tennis{i}" for i in range(8)], golf=["golf"], pingpong=["pingpong"], rand=[f"rand{i}" for i in range(24)]); G = sys.argv[1].split(",")
    jobs = [(K[g][i % len(K[g])], i, h, l) for g in G for i in range(n) for h in (0.0, 0.3, 1.0, 3.0) for l in (0, 1, -1)]
    with get_context("spawn").Pool(int(os.environ.get("J", 6))) as p: R = p.map(one, jobs, chunksize=4)
    for g in G:
        for h in (0.0, 0.3, 1.0, 3.0, None):
            x = [r for r in R if r[0][0] in K[g] and h in (None, r[0][2])]; s = [r[6] for r in x if r[6] is not None]
            print(f"{g:8} brought, held {'all' if h is None else h:>3} s n{len(x)}: rail {sum(r[1] for r in x)} | off its target p50/p90/max {np.median([r[2] for r in x]):.0f}/{np.percentile([r[2] for r in x], 90):.0f}/{max(r[2] for r in x):.0f} mm | tilt {np.median([r[3] for r in x]):.0f} drag {np.nanmedian([r[4] for r in x]):.0f} | within 10 mm after p50/p90 {np.median(s):.2f}/{np.percentile(s, 90):.2f} s, not in 7 s {len(x) - len(s)}", flush=True)
