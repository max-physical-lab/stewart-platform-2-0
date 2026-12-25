"""A camera whose noise is 0.02 mm at rest and grows with the ball's speed (REAL: 0.02 mm at rest, about 1 px beyond 600 px/s), or that hops 0.5 to 1 mm for one or two frames; main against the tree."""
import sys; import cases as c
from loop import *
if __name__ == "__main__": c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] * 2 + [f"rand{i}" for i in range(20)]
def fast(per, hop=0.0, mm=0.6):
    """sigma 0.02 mm + per mm at 300 mm/s; a hop of mm for one or two frames begins in a share `hop` of the frames"""
    def f(b, i):
        r = Run(b, i, at=(60.0, 0.0), noise=0.02); g = np.random.default_rng([i, 21]); st = [0, np.zeros(2)]
        def see(t, xy, n):
            v = math.hypot(r.x[2], r.x[3])
            if st[0] == 0 and g.random() < hop: st[0] = 1 + (g.random() < 0.5); a = g.uniform(0, 2*math.pi); st[1] = mm * np.array([math.cos(a), math.sin(a)])
            off = st[1] if st[0] else 0; st[0] = max(st[0] - 1, 0)
            return [(t, xy + g.normal(0, 1, 2) * per * v / 300 + off)]
        r.see = see; n = r.n; worst = []
        for k in range(8):
            to = g.uniform(-60, 60, 2); r.law.set_target(to); r.run(1.5); q = r.a(); m = q[:,0] > r.t - 0.25; worst.append(np.hypot(q[m,1]-to[0], q[m,2]-to[1]).max())
        return r.rails, float(np.max(worst))
    return f
if __name__ == "__main__":
  for per in (0.0, 0.5, 1.0, 2.0): c.case(f"sigma 0.02 + {per} mm at 300 mm/s", fast(per))
if __name__ == "__main__":
  for hop, mm in ((0.1, 0.6), (0.2, 0.6), (0.1, 1.5)): c.case(f"hops {mm} mm, {100*hop:.0f} %, + 0.5", fast(0.5, hop, mm))
