"""lab/nbev.py LAW TEST SEED TRUTH FROM TO STEP: the run along the last way (d: mm off the target along the line to it, and across)"""
import sys
sys.path.insert(0, "lab")
import nb, numpy as np
law, test, seed, truth, a, b, st = sys.argv[1:8]
v, r, base = nb.fly("" if law == "-" else law, test, int(seed), truth, keep=True)
prog = nb.balltests.program(test, int(seed))
print(v["points"], v.get("fail"), v.get("rail", {}).get("first_s"))
t = r[:, 0] - base
for q in np.arange(float(a), float(b), float(st)):
    k = np.searchsorted(t, q)
    if k >= len(t): break
    o = r[k]
    tg = np.array([x[1:] for x in prog.targets if x[0] <= q][-1] if prog.targets else (0, 0))
    e = o[1:3] - tg; n = tg / max(np.hypot(*tg), 1) if np.hypot(*e) < 1e-6 else e / np.hypot(*e)
    k0 = np.searchsorted(t, max([x[0] for x in prog.targets if x[0] <= q] or [0]))
    e0 = r[k0, 1:3] - tg; n = e0 / np.hypot(*e0); m = np.array([-n[1], n[0]])
    p = lambda z: f"{z @ n:5.0f},{z @ m:5.0f}"
    print(f"{q:6.2f} d {e@n:6.1f},{e@m:6.1f} est {(o[7:9]-tg)@n:6.1f},{(o[7:9]-tg)@m:6.1f} | v {p(o[3:5])} est {p(o[9:11])} | a {p(o[5:7])} | pull {p(o[15:17])} est {p(o[11:13])} | net {p(o[5:7]+o[15:17])} drag {o[13]:4.0f} {'LIES' if o[14] else ''}")
