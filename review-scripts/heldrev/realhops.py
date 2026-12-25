"""The camera as REAL's hops (hops.py, the author's model of the recordings), once as it is and once twice as often; targets each 1.5 s, then 6 s at rest at 60 mm, on a base that leans 2.1 deg."""
import sys; import cases as c
from loop import *; from hops import Hops
c.BALL = [f"tennis{i}" for i in range(8)] * 2 + ["golf", "pingpong"] + [f"rand{i}" for i in range(20)]
def case(name, f):
    rows = [(b, *f(b, i)) for i, b in enumerate(c.BALL)]; g = {"tennis": rows[:16], "golf/pp": rows[16:18], "rand": rows[18:]}
    print(f"{'new ' if NEW else 'main'} {name:18s} " + " | ".join(f"{n}: rail {sum(r[1] > 0 for r in rr)}/{len(rr)}, 1.5 s after a target worst {max(r[2] for r in rr):5.1f} med {np.median([r[2] for r in rr]):4.1f}, at rest off worst {max(r[3] for r in rr):5.1f} med {np.median([r[3] for r in rr]):4.1f}, plate sway worst {max(r[4] for r in rr):4.2f} med {np.median([r[4] for r in rr]):4.2f} deg" for n, rr in g.items()), flush=True)
def hops(scale):
    def f(b, i):
        g = np.random.default_rng([i, 21]); u = g.uniform(0, 2 * math.pi); l = 6327.0 * math.sin(math.radians(2.1)); h = Hops(i, scale=scale)
        r = Run(b, i, at=(60.0, 0.0), noise=0.0, lean=(l * math.cos(u), l * math.sin(u))); r.see = lambda t, xy, n: [(t, h(xy))]; w = []
        for k in range(8):
            to = g.uniform(-60, 60, 2); r.law.set_target(to); r.run(1.5); q = r.a(); m = q[:, 0] > r.t - .25; w.append(np.hypot(q[m, 1] - to[0], q[m, 2] - to[1]).max())
        r.law.set_target([60, 0]); r.run(8.0); q = r.a(); m = q[:, 0] > r.t - 5; a = q[m, 7:9]
        return r.rails, float(max(w)), float(np.hypot(q[m, 1] - 60, q[m, 2]).max()), float(np.degrees(np.ptp(a, axis=0).max() * 1.55 / G))
    return f
for s in (0.0, 1.0, 2.0): case(f"hops x{s:.0f}", hops(s))
