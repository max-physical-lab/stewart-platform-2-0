"""carry5's `stops` at 80 mm, with one of the filter's numbers kept at what it was before the hand while the hand has the ball."""
import sys; from loop import *
B = [f"tennis{i}" for i in range(8)] * 8 + ["golf", "pingpong"] * 8 + [f"rand{i}" for i in range(24)] * 2
def go(b, i, d, keep, most=None):
    g = np.random.default_rng([i, 43]); w, u = g.uniform(0, 2 * math.pi, 2); v = g.uniform(60, 200); r = Run(b, i); r.run(2.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)]); T = d / v + g.uniform(0, 0.4)
    was, wasP = r.kf._x.copy(), r.kf.P.copy()
    def held(t):
        if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
        return False
    r.held = held
    def each(s):
        for k in keep: s.kf._x[k] = was[k]; s.kf.P[k, :] = 0; s.kf.P[:, k] = 0; s.kf.P[k, k] = 0 if k in (9,) else wasP[k, k]
    r.run(T, each); a = float(np.hypot(*r.law.a)); r.run(4.0); q = r.a(); m = q[:, 0] > t0 + T; return r.rails > 0, float(np.hypot(q[m, 1], q[m, 2]).max()), a
idx = {"tennis": range(64), "golfpp": range(16), "rand": range(48)}
off = {"tennis": 0, "golfpp": 64, "rand": 80}
for name, keep in (("as it is", ()), ("gain kept", (9,)), ("level kept", (6, 7)), ("drag kept", (8,)), ("gain, level, drag kept", (6, 7, 8, 9)), ("pull and level kept", (4, 5, 6, 7)), ("all four", (4, 5, 6, 7, 8, 9))):
    s = []
    for n in idx:
        rr = [go(B[off[n] + i], i, 80, keep) for i in idx[n]]; s.append(f"{n}: rail {sum(x[0] for x in rr)}/{len(rr)} p90 {np.percentile([x[1] for x in rr], 90):.0f} tilt {np.median([x[2] for x in rr]):.0f} p90 {np.percentile([x[2] for x in rr], 90):.0f}")
    print(f"{name:24s} " + " | ".join(s), flush=True)
