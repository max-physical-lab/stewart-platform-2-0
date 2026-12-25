"""The runs of carry3.py that go farther than 8 mm out, each traced from the stop of the hand on."""
import sys; from loop import *
d = float(sys.argv[1])
for i in range(32):
    b = f"tennis{i % 8}"; g = np.random.default_rng([i, 41]); w, u = g.uniform(0, 2 * math.pi, 2); v = g.uniform(60, 200)
    r = Run(b, i); r.run(4.0); t0 = r.t; p0 = r.x[:2].copy(); e = np.array([math.cos(w), math.sin(w)]); hold = g.uniform(0, 3.0); T = d / v + hold
    def held(t):
        if t - t0 < T: r.x[:2] = p0 + e * min(v * (t - t0), d); return True
        return False
    r.held = held; log = []
    while r.t < t0 + T + 1.2:
        r.run(0.03)
        if r.kf.x is not None:
            x = r.kf._x; log.append(f"  {1e3 * (r.t - t0 - T):5.0f} ms ball {(r.x[:2]) @ e:4.0f} v {r.x[2:4] @ e:5.0f} | tilt {r.law.a @ e:6.0f} said vel {x[2:4] @ e:5.0f} pull {x[4:6] @ e:6.0f} level {x[6:8] @ e:5.0f} drag {x[8]:5.0f} gain {x[9]:5.2f} lies {int(r.kf.lies)} push {r.law.push:5.0f}")
    r.run(3.0); q = r.a(); m = q[:, 0] > t0 + T; far = np.hypot(q[m, 1], q[m, 2]).max() - np.hypot(*(p0 + e * d))
    if far > 8: print(f"run {i} {b} v {v:.0f} hold {hold:.2f} out {far:.0f} rails {r.rails}"); print("\n".join(log[max(0, int((d / v) / 0.03) - 6):]))
