"""lab/ev.py LAW TEST SEED TRUTH FROM TO [STEP]: along the line to the target: d (mm off), v, est v, plate a, true pull g, est pull, est drag, lies"""
import sys
sys.path.insert(0, "lab")
import numpy as np, fast, math
law, test, seed, truth, t0, t1 = sys.argv[1:7]
step = float(sys.argv[7]) if len(sys.argv) > 7 else 0.05
rec = []
tape = []
kf0 = None
orig = fast.make_law
def mk(name):
    l, nk = orig(name)
    w = l._want
    def want(t, est):
        u = w(t, est)
        rec.append((t, *l.r, *est["pos"], *est["vel"], *est.get("bias", (0, 0)), *u, *l.a, est.get("drag", 0), est.get("held", 0), l.way is not None))
        return u
    l._want = want
    return l, nk
fast.make_law = mk
v, rows, b = fast.fly(law, test, int(seed), truth, keep=True, tape=tape)
rec = np.array(rec, float)
T = np.array([r[0] for r in tape]); S = np.array([[*r[3], *r[4]] for r in tape])
print(v["points"])
u = None
for q in np.arange(float(t0), float(t1), step):
    r = rec[np.searchsorted(rec[:, 0], q + b)]; s = S[np.searchsorted(T, q + b)]
    tg = r[1:3]
    if u is None or abs(tg - u[1]).sum() > 0:
        e = s[:2] - tg; u = (e / max(np.hypot(*e), 1e-9), tg)
    n = u[0]; m = np.array([-n[1], n[0]])
    p = lambda x: f"{x @ n:5.0f},{x @ m:4.0f}"
    print(f"{q:6.2f} d {(s[:2]-tg)@n:6.1f},{(s[:2]-tg)@m:5.1f} est {(r[3:5]-tg)@n:6.1f} | v {p(s[2:4])} est {p(r[5:7])} | a {p(r[11:13])} u {p(r[9:11])} | pull {p(s[4:6])} est {p(r[7:9])} drag {r[13]:4.0f} {'LIES' if r[14] else '    '} {'way' if r[15] else ''}")
