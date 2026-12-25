"""Which balls stay away on a leaning base (seeds.py's `lean`, sampled ones), and whether they get there later. who.py DEG SECS"""
import sys; ARG = sys.argv[1:]; import cases as c; from loop import *
deg, secs = float(ARG[0]), float(ARG[1]); B = [f"rand{i}" for i in range(24)] * 2; out = []
for k, b in enumerate(B):
    i = 156 + k; g = np.random.default_rng([i, 61]); u, w = g.uniform(0, 2 * math.pi, 2); l = 6327.0 * math.sin(math.radians(deg)); r = Run(b, i, at=(50 * math.cos(w), 50 * math.sin(w)), lean=(l * math.cos(u), l * math.sin(u))).run(secs)
    f = c.far(r.a(), 4, 8); z = r.kf.state() if NEW else {}; q = r.a()
    if f > 12: out.append((b, i, round(f), "at the end", round(float(np.hypot(q[-1, 1], q[-1, 2]))), "tilt", np.round(r.law.a), "lean", np.round(r.lean), "lies", z.get("lies"), "drag", round(z.get("drag", -1)), "push", round(getattr(r.law, "push", 0)), "level", np.round(z.get("level", 0)), "holds", BALLS[b][2] if False else ""))
print(ARG, *out, sep="\n  ")
