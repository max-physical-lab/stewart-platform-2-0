"""A slow hand: 15 to 60 mm/s, 30 to 80 mm out, lets go 0 to 0.4 s after it stops, or after 1 to 3 s."""
import sys; from loop import *
def go(b, i, late):
    g = np.random.default_rng([i, 47]); w = g.uniform(0, 2 * math.pi); v, d = g.uniform(15, 60), g.uniform(30, 80); r = Run(b, i); r.run(2.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)]); T = d / v + (g.uniform(1, 3) if late else g.uniform(0, 0.4))
    def held(t):
        if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
        return False
    r.held = held; r.run(T); a = float(np.hypot(*r.law.a)); r.run(4.0); q = r.a(); m = q[:, 0] > t0 + T; return r.rails > 0, float(np.hypot(q[m, 1], q[m, 2]).max()) - d, a
for late in (False, True):
    s = []
    for n, balls in (("tennis", [f"tennis{i}" for i in range(8)] * 12), ("golfpp", ["golf", "pingpong"] * 24), ("rand", [f"rand{i}" for i in range(24)] * 3)):
        rr = [go(b, 2000 + i, late) for i, b in enumerate(balls)]; p = [x[1] for x in rr]; a = [x[2] for x in rr]
        s.append(f"{n}: rail {sum(x[0] for x in rr)}/{len(rr)} farther out by p90 {np.percentile(p, 90):.0f} max {max(p):.0f} tilt {np.median(a):.0f} p90 {np.percentile(a, 90):.0f}")
    print(f"{'new ' if NEW else 'main'} slow hand, lets go {'after 1 to 3 s' if late else 'at once'}: " + " | ".join(s), flush=True)
