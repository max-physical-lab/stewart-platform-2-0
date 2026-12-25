"""laid.py BALLS [N] : a ball laid down 20, 50 or 80 mm off its target, held 0.1 to 1 s and let go (0 to 20 mm/s), base level or leaning 2.1 deg either way of it.
REAL's camera hops. BALLS of tennis, golf, pingpong, rand; N of each a case."""
import sys, os, math
for d in ("labtz", "rev"): sys.path.insert(0, os.path.join(os.getcwd(), d))
sys.path.insert(0, os.getcwd())
from multiprocessing import get_context
def one(a):
    import numpy as np
    from loop import Run
    from hops import Hops
    b, i, d, hold, lean = a; g = np.random.default_rng([i, int(d), int(hold * 10), 71]); w = g.uniform(0, 2 * math.pi); e = np.array([math.cos(w), math.sin(w)])
    l = 6327.0 * math.sin(math.radians(2.1)) * lean * e
    r = Run(b, i, at=tuple(d * e), lean=(l[0], l[1]), noise=0.0); h = Hops(i); r.see = lambda t, xy, n: [(t, h(xy))]
    p0 = r.x[:2].copy(); u = g.uniform(0, 2 * math.pi); v = g.uniform(0, 20) * np.array([math.cos(u), math.sin(u)])
    def held(t):
        if t < hold: r.x[:2] = p0; return True
        return False
    r.held = held; r.run(hold); r.x[2:4] = v; r.x[16] = 0.0; q = float(np.hypot(*r.law.a)); r.run(7.0)
    z = r.a(); m = z[:, 0] > hold; off = np.hypot(z[m, 1], z[m, 2]); w10 = np.flatnonzero(off > 10)
    return a, r.rails > 0, float(-(z[m, 1:3] @ e).min()), float(off.max() - d), q, None if off[-1] > 10 else float(z[m, 0][w10[-1]] - hold) if len(w10) else 0.0
if __name__ == "__main__":
    import numpy as np
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 16
    K = dict(tennis=[f"tennis{i}" for i in range(8)], golf=["golf"], pingpong=["pingpong"], rand=[f"rand{i}" for i in range(24)]); G = sys.argv[1].split(",")
    jobs = [(K[g][i % len(K[g])], i, d, h, l) for g in G for i in range(n) for d in (20, 50, 80) for h in (0.1, 0.3, 0.6, 1.0) for l in (0, 1, -1)]
    with get_context("spawn").Pool(int(os.environ.get("J", 6))) as p: R = p.map(one, jobs, chunksize=8)
    for g in G:
        for h in (0.1, 0.3, 0.6, 1.0, None):
            x = [r for r in R if r[0][0] in K[g] and h in (None, r[0][3])]; s = [r[5] for r in x if r[5] is not None]
            print(f"{g:8} held {'all' if h is None else h:>3} s n{len(x)}: rail {sum(r[1] for r in x)} | past its target p50/p90/max {np.median([r[2] for r in x]):.0f}/{np.percentile([r[2] for r in x], 90):.0f}/{max(r[2] for r in x):.0f} mm | farther out {max(r[3] for r in x):.0f} | tilt {np.median([r[4] for r in x]):.0f} | within 10 mm after p50/p90 {np.median(s):.2f}/{np.percentile(s, 90):.2f} s, not in 7 s {len(x) - len(s)}", flush=True)
