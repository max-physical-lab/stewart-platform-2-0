"""Which carried balls go far, and what the filter and law had when the hand let go."""
import sys, cases as c
from loop import *
rows = []
for d in (30, 60, 80):
    for i in range(32):
        b = f"tennis{i % 8}"; g = np.random.default_rng([i, 41]); w, u = g.uniform(0, 2 * math.pi, 2); v = g.uniform(60, 200)
        r = Run(b, i); r.run(4.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)]); hold = g.uniform(0, 3.0); T = d / v + hold
        def held(t):
            if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
            return False
        r.held = held; r.run(T); s = r.kf.state(); a = r.law.a.copy(); r.run(5.0); q = r.a(); m = q[:, 0] > t0 + T
        far = np.hypot(q[m, 1], q[m, 2]); along = q[m, 1] * e[0] + q[m, 2] * e[1]
        rows.append((far.max() - d, d, i, v, hold, r.rails, along.min(), along.max(), a @ e, s["pull"] @ e, s["level"] @ e, s["drag"] if np.isscalar(s["drag"]) else np.hypot(*np.atleast_1d(s["drag"])), s["lies"], s["vel"] @ e))
rows.sort(reverse=True)
for x in rows[:14] + rows[40:44]: print("out %5.0f d %d i %2d v %3.0f hold %.2f rail %d along %5.0f..%4.0f | tilt %5.0f pull %5.0f level %5.0f drag %4.0f lies %s vel %4.0f" % x)
