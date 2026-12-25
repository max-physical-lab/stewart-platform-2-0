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
