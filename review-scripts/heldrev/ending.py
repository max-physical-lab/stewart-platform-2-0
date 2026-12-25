"""A ball laid 60 mm off on a base that leans DEG, balanced for SECS, then the balance ends and the plate goes to its level: how far off level it is left, and which balls it loses in 6 s.
ending.py DEG... (balls as they are in the plant; seeds shared by every law)"""
import sys; DEGS = [float(a) for a in sys.argv[1:]] or [2.1]; import cases as c; from loop import *
GRP = dict(tennis=[f"tennis{i}" for i in range(8)] * 8, golfpp=["golf", "pingpong"] * 8, rand=[f"rand{i}" for i in range(24)] * 2)
class Over:
    """The filter from the end on: no ball, the level it had."""
    def __init__(s, kf): s.kf, s.x, s.e = kf, None, ({"ok": False, "level": kf.state()["level"].copy()} if NEW else {"ok": False, "bias": np.zeros(2)})
def go(b, i, deg, secs):
    g = np.random.default_rng([i, 71]); u, w = g.uniform(0, 2 * math.pi, 2); l = 6327.0 * math.sin(math.radians(deg)); r = Run(b, i, at=(60 * math.cos(w), 60 * math.sin(w)), lean=(l * math.cos(u), l * math.sin(u))).run(secs)
    p0 = r.x[:2].copy(); lv = -r.kf.state()["level"] if NEW and r.kf.x is not None else (-r.learn if not NEW else np.zeros(2)); lv = np.array(lv, float)
    est = {"ok": False, "level": -lv, "bias": -lv}; law = r.law
    r.kf = type("K", (), dict(t=r.kf.t, x=None, seen=0.0, predict=lambda s, *a: None, correct=lambda s, *a: None, restart=lambda s: None, state=lambda s: dict(est)))()
    if not NEW: r.learn = -lv
    n0 = r.rails; r.run(6.0); return float(np.hypot(*(lv + r.lean))), float(np.hypot(*(r.x[:2] - p0))), r.rails > n0, float(np.hypot(*r.x[2:4]))
for deg in DEGS:
    for secs in (2.0, 6.0):
        s = []
        for n, balls in GRP.items():
            rr = [go(b, 500 + i, deg, secs) for i, b in enumerate(balls)]; o = [x[0] for x in rr]
            s.append(f"{n}: rail {sum(x[2] for x in rr)}/{len(rr)} moved 20 mm {sum(x[1] > 20 for x in rr)} level off med {np.median(o):.0f} p90 {np.percentile(o, 90):.0f} max {max(o):.0f}")
        print(f"{'new ' if NEW else 'main'} lean {deg} ends after {secs:.0f} s: " + " | ".join(s), flush=True)
