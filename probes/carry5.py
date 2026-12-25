"""A hand that carries the ball off and lets go soon: after 0 to 0.4 s, or while it still goes. Rail runs, how far from the middle after it, the tilt at the let-go."""
import sys; from loop import *
GRP = dict(tennis=[f"tennis{i}" for i in range(8)] * 8, golfpp=["golf", "pingpong"] * 8, rand=[f"rand{i}" for i in range(24)] * 2)
def go(b, i, d, kind, rolled):
    g = np.random.default_rng([i, 43]); w, u = g.uniform(0, 2 * math.pi, 2); v = g.uniform(60, 200); r = Run(b, i)
    if rolled:
        for x, y in ((40, 0), (0, 40), (-40, 0), (0, 0)): r.law.set_target([x, y]); r.run(1.2)
    r.run(2.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)]); T = d / v + (g.uniform(0, 0.4) if kind == "stops" else 0.0)
    def held(t):
        if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
        return False
    r.held = held; r.run(T); a = float(np.hypot(*r.law.a))
    if kind != "stops": r.held = None; r.x[2:4] = v * e; r.x[16] = 0
    r.run(4.0); q = r.a(); m = q[:, 0] > t0 + T; return r.rails > 0, float(np.hypot(q[m, 1], q[m, 2]).max()), a
for rolled in (False, True):
    for kind in ("stops", "goes on"):
        for d in (40, 60, 80) if kind == "stops" else (30, 50):
            s = []
            for n, balls in GRP.items():
                rr = [go(b, i, d, kind, rolled) for i, b in enumerate(balls)]; p = [x[1] for x in rr]
                s.append(f"{n}: rail {sum(x[0] for x in rr)}/{len(rr)} out to {np.median(p):.0f} p90 {np.percentile(p, 90):.0f} max {max(p):.0f} tilt {np.median([x[2] for x in rr]):.0f}")
            print(f"{'new ' if NEW else 'main'} {'rolled before' if rolled else 'only lay     '} {kind:8s} at {d}: " + " | ".join(s), flush=True)
