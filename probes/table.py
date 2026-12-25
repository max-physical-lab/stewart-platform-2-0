"""table.py [PART] : hand stops (0.1 to 3 s held, 30 and 60 mm out at 120 mm/s, base leaning 0 and 2.1 deg either way of the hand's) and balls that roll out by themselves and are then called 60 mm away. REAL's camera hops and noise."""
import sys, os, math
sys.path.insert(0, os.path.join(os.getcwd(), "rev")); sys.path.insert(0, os.path.join(os.getcwd(), "labtz")); sys.path.insert(0, os.getcwd())
from multiprocessing import get_context
LOW = ["golf", "pingpong"]
class Still:
    def __init__(s, law): s.law = law; import numpy as np; s.a = np.zeros(2); s.push = 0.0
    def __call__(s, t, e): return None
def one(a):
    import numpy as np
    from loop import Run
    from hops import Hops
    b, i, d, hold, lean = a; g = np.random.default_rng([i, 53]); w = g.uniform(0, 2 * math.pi); e = np.array([math.cos(w), math.sin(w)])
    l = 6327.0 * math.sin(math.radians(2.1)) * lean * e
    r = Run(b, i, lean=(l[0], l[1]), noise=0.0); h = Hops(i); r.see = lambda t, xy, n: [(t, h(xy))]
    if d:
        r.run(3.0); t0 = r.t; p0 = r.x[:2].copy(); T = d / 120.0 + hold
        def held(t):
            if t - t0 < T: r.x[:2] = p0 + e * min(120.0 * (t - t0), d); return True
            return False
        r.held = held; r.run(T); q = float(np.hypot(*r.law.a)); dr = r.kf.state().get("drag", math.nan); r.run(7.0)
        z = r.a(); m = z[:, 0] > t0 + T; off = np.hypot(z[m, 1], z[m, 2]); w10 = np.flatnonzero(off > 10)
        return a, r.rails > 0, float(-(z[m, 1:3] @ e).min()), q, dr, float(np.median(off[-400:])), None if off[-1] > 10 else float(z[m, 0][w10[-1]] - t0 - T) if len(w10) else 0.0
    law = r.law; r.law = Still(law); v = g.uniform(120, 220); r.x[:2] = -50 * e; r.x[2:4] = v * e; r.x[16] = 0.0
    way = []
    r.run(3.0, lambda s: way.append((s.t, *s.x[:4]))); way = np.array(way); k = np.flatnonzero(np.hypot(way[:, 3], way[:, 4]) < 1.0)
    L = float((way[k[0], 1:3] - way[0, 1:3]) @ e) if len(k) else math.nan; true = v * v / 2 / L if len(k) else math.nan; dr = r.kf.state().get("drag", math.nan)
    r.law = law; r.law.reset(r.t); r.law.set_target(r.x[:2] - 60 * e); t0 = r.t; at = r.x[:2] - 60 * e; r.run(4.0); z = r.a(); m = z[:, 0] > t0; off = np.hypot(z[m, 1] - at[0], z[m, 2] - at[1]); w10 = np.flatnonzero(off > 10)
    return a, r.rails > 0, true, 0.0, dr, float(np.median(off[-400:])), None if off[-1] > 10 else float(z[m, 0][w10[-1]] - t0)
if __name__ == "__main__":
    import numpy as np
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    T, L = [f"tennis{i % 8}" for i in range(2 * n)], [LOW[i % 2] for i in range(n)]
    jobs = [(b, i, d, h, l) for d in (30, 60) for h in (0.1, 0.3, 0.6, 1.5, 3.0) for B in (T, L) for l in (0, 1, -1) for i, b in enumerate(B)] + [(b, i, 0, 0, 0) for i, b in enumerate(T * 2)]
    with get_context("spawn").Pool(int(os.environ.get("J", 6))) as p: R = p.map(one, jobs, chunksize=4)
    q = lambda x, k: np.percentile(x, k)
    for name, B in (("tennis", T), ("low", L)):
        for d in (30, 60):
            for h in (0.1, 0.3, 0.6, 1.5, 3.0):
                x = [r for r in R if r[0][2] == d and r[0][3] == h and r[0][0] in B]
                print(f"{name:7} {d} mm held {h:3.1f} s n{len(x)}: rail {sum(r[1] for r in x)} past max {max(r[2] for r in x):4.0f} median {np.median([r[2] for r in x]):4.0f} | tilt {np.median([r[3] for r in x]):5.0f}/{max(r[3] for r in x):5.0f} drag {np.nanmedian([r[4] for r in x]):4.0f}/{np.nanmax([r[4] for r in x]):4.0f} | not within 10 mm after 7 s {sum(r[6] is None for r in x)}", flush=True)
    x = [r for r in R if r[0][2] == 0]
    print(f"rolls out n{len(x)}: true drag {np.nanmedian([r[2] for r in x]):.0f}, said {np.nanmedian([r[4] for r in x]):.0f} (p10 {np.nanpercentile([r[4] for r in x], 10):.0f} p90 {np.nanpercentile([r[4] for r in x], 90):.0f}); called 60 mm away: within 10 mm {sum(r[6] is not None for r in x)}/{len(x)}, in s p50 {np.median([r[6] for r in x if r[6] is not None]):.2f} p90 {q([r[6] for r in x if r[6] is not None], 90):.2f}, off at the end {np.median([r[5] for r in x]):.1f}")
