"""What of the filter's state makes the plate throw a carried ball: the same runs with one of them kept, while the hand has the ball, at what it was before."""
import sys, cases as c
from loop import *
def go(i, d, keep):
    b = f"tennis{i % 8}"; g = np.random.default_rng([i, 41]); w, u = g.uniform(0, 2 * math.pi, 2); v = g.uniform(60, 200)
    r = Run(b, i); r.run(4.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)]); T = d / v + g.uniform(0, 3.0)
    was = r.kf._x.copy(); wasP = r.kf.P.copy()
    def held(t):
        if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
        return False
    r.held = held
    def each(s):
        for k in keep:
            s.kf._x[k] = was[k]; s.kf.P[k, :] = 0; s.kf.P[:, k] = 0; s.kf.P[k, k] = wasP[k, k]
    r.run(T, each); r.run(5.0); q = r.a(); m = q[:, 0] > t0 + T; far = np.hypot(q[m, 1], q[m, 2]); return r.rails > 0, far.max() - d, was[8]
for name, keep in (("as it is", ()), ("drag kept", (8,)), ("level kept", (6, 7)), ("pull and level kept", (4, 5, 6, 7)), ("gain kept", (9,)), ("drag and level kept", (6, 7, 8))):
    for d in (30, 60, 80):
        rr = [go(i, d, keep) for i in range(32)]; p = [x[1] for x in rr]
        print(f"{name:22s} d {d}: rail {sum(x[0] for x in rr)}/32 farther out by median {np.median(p):.0f} p90 {np.percentile(p, 90):.0f} max {max(p):.0f}  drag before {np.median([x[2] for x in rr]):.0f}", flush=True)
