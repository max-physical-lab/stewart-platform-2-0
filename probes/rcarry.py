"""A hand takes the ball from its target, brings it d mm away at v mm/s, holds it there for a while and lets go, on a base that leans: rail runs and the farthest from the middle after that."""
import sys, cases as c
from loop import *
GRP = dict(tennis=[f"tennis{i}" for i in range(8)] * 4, golfpp=["golf", "pingpong"] * 8, rand=[f"rand{i}" for i in range(24)] * 2)
def go(b, i, d, lean, hold):
    g = np.random.default_rng([i, 41]); w, u = g.uniform(0, 2 * math.pi, 2); v = g.uniform(60, 200)
    l = 6327.0 * math.sin(math.radians(lean)); r = Run(b, i, lean=(l * math.cos(u), l * math.sin(u))); r.run(4.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)])
    T = d / v + (hold if hold is not None else g.uniform(0, 3.0))
    def held(t):
        if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
        return False
    r.held = held; r.run(T + 5.0); q = r.a(); m = q[:, 0] > t0 + T; far = np.hypot(q[m, 1], q[m, 2])
    end = np.hypot(q[q[:, 0] > r.t - 1, 1], q[q[:, 0] > r.t - 1, 2]).max()
    return r.rails > 0, float(far.max()) - d, end
for lean in (0.0, 2.1):
    for d in (30, 60, 80):
        s = []
        for n, balls in GRP.items():
            rr = [go(b, i, d, lean, None) for i, b in enumerate(balls)]; p = [x[1] for x in rr]
            s.append(f"{n}: rail {sum(x[0] for x in rr)}/{len(rr)} farther out by {np.median(p):.0f} p90 {np.percentile(p, 90):.0f} max {max(p):.0f}, ends {np.median([x[2] for x in rr]):.0f} max {max(x[2] for x in rr):.0f}")
        print(f"{'new ' if NEW else 'main'} lean {lean} carried {d} mm: " + " | ".join(s), flush=True)
