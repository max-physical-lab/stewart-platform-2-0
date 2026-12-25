"""What a ball must go on teaching. (1) First placed on a base that leans 2.1 deg, 0 to 70 mm off its target: the level it teaches, 1 to 8 s later, off the true one,
the farthest it goes past, where it ends. (2) A ball that rolls out by itself on a still plate: the drag the filter has then, off what its way says (v²/2L).
Where a tree says so (kf._m has no count of its own), how often the rule for a hand spoke is told by the level's jumps."""
import sys; from loop import *
GRP = dict(tennis=[f"tennis{i}" for i in range(8)] * 4, golfpp=["golf", "pingpong"] * 4, rand=[f"rand{i}" for i in range(24)])
def lvl(r):
    if NEW: return np.array(r.kf.state()["level"])
    return np.array(r.learn)
def placed(b, i, deg):
    g = np.random.default_rng([i, 51]); u, w = g.uniform(0, 2 * math.pi, 2); d = g.uniform(0, 70); l = 6327.0 * math.sin(math.radians(deg))
    lean = np.array([l * math.cos(u), l * math.sin(u)]); r = Run(b, i, at=(d * math.cos(w), d * math.sin(w)), lean=tuple(lean)); off = []
    for T in (1, 2, 4, 8): r.run(T - r.t); off.append(float(np.hypot(*(lvl(r) - lean * (1 + r.k) / (1 + r.k)))))
    q = r.a(); R = np.hypot(q[:, 1], q[:, 2]); return r.rails > 0, float(R[q[:, 0] > 1].max()), float(R[q[:, 0] > 7].max()), *off
class Still:
    a, push = np.zeros(2), 0.0
    def __call__(s, t, e): pass
def out(b, i):
    g = np.random.default_rng([i, 52]); w = g.uniform(0, 2 * math.pi); v = g.uniform(60, 180); e = np.array([math.cos(w), math.sin(w)])
    r = Run(b, i, at=tuple(-60 * e), v=tuple(v * e), lean=(0.0, 0.0)); r.law = Still(); r.run(6.0); q = r.a()
    if r.rails or np.hypot(q[-1, 3], q[-1, 4]) > 1: return None
    L = np.hypot(q[-1, 1] + 60 * e[0], q[-1, 2] + 60 * e[1]); true = v * v / 2 / L; return true, float(r.kf.state()["drag"]) if NEW else np.nan, float(np.hypot(*lvl(r)))
for deg in (0.0, 2.1):
    s = []
    for n, balls in GRP.items():
        rr = np.array([placed(b, i, deg) for i, b in enumerate(balls)], float)
        s.append(f"{n}: rail {int(rr[:, 0].sum())}/{len(rr)} past max {rr[:, 1].max():.0f} ends med {np.median(rr[:, 2]):.1f} max {rr[:, 2].max():.0f} level off at 1/2/4/8 s med " + "/".join(f"{x:.0f}" for x in np.median(rr[:, 3:], axis=0)) + " max " + "/".join(f"{x:.0f}" for x in rr[:, 3:].max(axis=0)))
    print(f"{'new ' if NEW else 'main'} placed, lean {deg}: " + " | ".join(s), flush=True)
s = []
for n in ("tennis", "rand"):
    rr = [x for i, b in enumerate(GRP[n]) if (x := out(b, i)) is not None]
    if rr: rr = np.array(rr); d = rr[:, 1] - rr[:, 0]; s.append(f"{n}: {len(rr)} runs, true {np.median(rr[:, 0]):.0f}, said {np.median(rr[:, 1]):.0f}, off med {np.median(d):+.0f} p10 {np.percentile(d, 10):+.0f} p90 {np.percentile(d, 90):+.0f}, level said med {np.median(rr[:, 2]):.0f} max {rr[:, 2].max():.0f}")
print(f"{'new ' if NEW else 'main'} rolls out: " + " | ".join(s), flush=True)
