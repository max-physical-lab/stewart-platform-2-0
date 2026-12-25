"""The closed loop's answer to a planted fault: a handful of cases, 8 tennis, 2, 20 sampled."""
import cases as c
from loop import *
from more import hit
import round2 as z
c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] + [f"rand{i}" for i in range(20)]
def goals(b, i):
    r = Run(b, i, at=(60.0, 0.0)); g = np.random.default_rng([i, 3]); w = []
    for k in range(6): to = g.uniform(-70, 70, 2); r.law.set_target(to); r.run(1.6); q = r.a(); m = q[:,0] > r.t - .2; w.append(np.hypot(q[m,1]-to[0], q[m,2]-to[1]).max())
    return r.rails, max(w)
def thrown(b, i):
    r = Run(b, i, at=(-60.0, 0.0)).run(1.0); r.law.set_target([-60, 0]); r.run(2.0); r.law.throw((0, 0), (150.0, 0.0)); r.run(5.0); q = r.a(); return r.rails, float(np.hypot(q[q[:,0] > 7, 1], q[q[:,0] > 7, 2]).max())
def gone(b, i):
    r = Run(b, i, at=(60.0, 0.0)); r.run(1.0); r.law.set_target([-30, 20]); r.run(0.4); t = r.t; r.blind = lambda x: t <= x < t + 0.3; r.run(4.0); return r.rails, c.far(r.a(), t + 1, 9)
for n, f in (("goals, 1.6 s each", goals), ("thrown at 150", thrown), ("not seen 0.3 s", gone), ("hand20", c.hand20), ("stall", c.stall), ("lean4", c.lean4), ("start16", c.start16)): c.case(n, f)
