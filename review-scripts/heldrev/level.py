"""What is known of the plate's level (117 mm/s^2, 1.06 deg off) after some seconds of moves; and a ball lost to the camera for 1 s from then on, once lying at rest and once on its way."""
import sys; import cases as c
from loop import *
c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] * 3 + [f"rand{i}" for i in range(24)]
def groups(rows): return (("tennis", rows[:8]), ("golf/pp", rows[8:14]), ("rand", rows[14:]))
rows = []
for i, b in enumerate(c.BALL):
    r = Run(b, i, at=(60.0, 0.0)); g = np.random.default_rng(i); e = []
    for k in range(12):
        r.run(2.0); lv = r.kf.state()["level"] if NEW else r.learn; e.append(np.hypot(*(np.array(lv) - r.lean))); r.law.set_target(g.uniform(-60, 60, 2))
    rows.append(e)
for n, q in groups(rows): print("new " if NEW else "main", f"{n:8s} level off by, mm/s^2, after 2, 4, 8, 16, 24 s: median", *[f"{np.median([e[k] for e in q]):.0f}" for k in (0, 1, 3, 7, 11)], "worst", *[f"{max(e[k] for e in q):.0f}" for k in (0, 1, 3, 7, 11)])
for what in ("at rest", "on its way"):
    for secs in (0.4, 1.0):
        rows = []
        for i, b in enumerate(c.BALL):
            r = Run(b, i, at=(60.0, 0.0)); g = np.random.default_rng(i)
            for k in range(4): r.run(2.0); r.law.set_target(g.uniform(-60, 60, 2))
            r.law.set_target([0, 0]); r.run(3.0 if what == "at rest" else 0.25); t = r.t; r.blind = lambda x: t <= x < t + secs; r.run(4.0); q = r.a(); m = q[:,0] > t
            rows.append((r.rails, float(np.hypot(q[m,1], q[m,2]).max())))
        for n, q in groups(rows): print("new " if NEW else "main", f"{n:8s} not seen {secs} s, {what}: rail {sum(x[0] > 0 for x in q)}/{len(q)}, farthest off median {np.median([x[1] for x in q]):.0f} worst {max(x[1] for x in q):.0f}")
