"""c10.py N : a slow hand, 15 to 60 mm/s, 30 to 80 mm out, lets go at once or after 1 to 3 s (reader 1's carry10, its seeds), N/2 tennis, N/4 golf and pingpong, N/4 sampled each."""
import sys, os, math
sys.path.insert(0, os.path.join(os.getcwd(), "rev")); sys.path.insert(0, os.getcwd())
from multiprocessing import get_context
def one(a):
    import numpy as np
    from loop import Run
    b, i, late = a
    g = np.random.default_rng([i, 47]); w = g.uniform(0, 2 * math.pi); v, d = g.uniform(15, 60), g.uniform(30, 80); r = Run(b, i); r.run(2.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)]); T = d / v + (g.uniform(1, 3) if late else g.uniform(0, 0.4))
    def held(t):
        if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
        return False
    r.held = held; r.run(T); q = float(np.hypot(*r.law.a)); dr = r.kf.state().get("drag", 0.0); r.run(4.0); z = r.a(); m = z[:, 0] > t0 + T
    return a, r.rails > 0, float(np.hypot(z[m, 1], z[m, 2]).max()) - d, q, dr
if __name__ == "__main__":
    import numpy as np
    N = int(sys.argv[1])
    G = dict(tennis=[f"tennis{i}" for i in range(8)] * 12, golfpp=["golf", "pingpong"] * 24, rand=[f"rand{i}" for i in range(24)] * 3)
    n = dict(tennis=N // 2, golfpp=N // 4, rand=N // 4)
    jobs = [(b, 2000 + i, l) for l in (False, True) for g in G for i, b in enumerate(G[g][: n[g]])]
    with get_context("spawn").Pool(int(os.environ.get("J", 6))) as p: R = p.map(one, jobs, chunksize=4)
    for g in G:
        s = []
        for l in (False, True):
            q = [r for r in R if r[0][2] == l and r[0][0] in G[g]]; f = [x[2] for x in q]
            s.append(f"{'late' if l else 'at once'}: rail {sum(x[1] for x in q)}/{len(q)} out p90 {np.percentile(f, 90):.0f} max {max(f):.0f} tilt {np.median([x[3] for x in q]):.0f}/{np.percentile([x[3] for x in q], 90):.0f} drag {np.median([x[4] for x in q]):.0f}/{np.percentile([x[4] for x in q], 90):.0f}")
        print(f"{g:7}" + " | ".join(s), flush=True)
