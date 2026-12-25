"""What the odd frames' rule could do wrong: noise that rises at once, a camera that finds one other thing again and again, a ball that is really hit; and targets that come faster than a push builds up."""
import sys; import cases as c
from loop import *
def rises(s1, t1=3.0, t2=6.0, at=60.0, moves=False):
    """the frames' sigma 0.15, from t1 to t2 s1 mm"""
    def f(b, i):
        r = Run(b, i, at=(at, 0.0)); g = np.random.default_rng([i, 9])
        r.see = lambda t, xy, n: [(t, xy + (g.normal(0, s1, 2) if t1 <= t < t2 else 0))]
        for k in range(10):
            r.run(0.9)
            if moves: r.law.set_target(g.uniform(-60, 60, 2))
        r.law.set_target([0, 0]); r.run(3.0); q = r.a()
        return r.rails, c.far(q, 3, 12)
    return f
def spot(share, run=3.0, moves=True):
    """a share of the frames finds a thing at (-50, 40), `run` frames in a row on average"""
    def f(b, i):
        r = Run(b, i, at=(60.0, 0.0)); g = np.random.default_rng([i, 11]); st = [False]
        def see(t, xy, n):
            if t < 1: return [(t, xy)]
            st[0] = (g.random() > 1 / run) if st[0] else (g.random() < share / (1 - share) / run)
            return [(t, np.array([-50.0, 40.0]) + g.normal(0, .15, 2) if st[0] else xy)]
        r.see = see
        for k in range(8):
            r.run(1.0)
            if moves: r.law.set_target(g.uniform(-60, 60, 2))
        r.law.set_target([0, 0]); r.run(3.0); q = r.a()
        return r.rails, c.far(q, 9, 11)
    return f
def hit(v, lie):
    """hit at v mm/s; how far it goes"""
    def f(b, i):
        r = Run(b, i).run(3.0 if lie else 2.0); g = np.random.default_rng([i, 13]); a = g.uniform(0, 2 * math.pi)
        if not lie: r.law.set_target([40, 0]); r.run(0.6)
        r.x[2:4] += v * np.array([math.cos(a), math.sin(a)]); r.x[16] = 0; t = r.t; r.run(4.0); q = r.a(); m = q[:,0] > t
        return r.rails, float(np.hypot(q[m,1] - (0 if lie else 40), q[m,2]).max())
    return f
def nags(step, every):
    """a target 40 mm off told again and again, each `step` mm beside the last, every `every` s, for 6 s: how far from it the ball is then"""
    def f(b, i):
        r = Run(b, i); r.run(1.0); k = 0
        while r.t < 7.0: r.law.set_target([40.0 + step * (k % 2), 0]); r.run(every); k += 1
        q = r.a(); m = q[:,0] > 6.0; return r.rails, float(np.hypot(q[m,1] - 40, q[m,2]).max())
    return f
def carried(b, i):
    """a hand takes the ball that lies 50 mm along at 100 mm/s and lets go"""
    r = Run(b, i).run(3.0); t = r.t
    def held(u):
        r.x[0] = min(100 * (u - t), 50.0); return u - t < 0.6
    r.held = held; r.run(5.0); q = r.a(); m = q[:,0] > t + 0.6; return r.rails, max(0, -q[m,1].min())
def passed():
    """the share of frames passed over, by balls, with none misdetected; and how long at a stretch"""
    from control import kfkernel as K
    for noise in (0.05, 0.15, 0.4):
        for grp, balls in (("tennis", [f"tennis{i}" for i in range(8)]), ("golf/pp", ["golf", "pingpong"]), ("rand", [f"rand{i}" for i in range(24)])):
            share, most, rolls = [], 0, []
            for i, b in enumerate(balls):
                r = Run(b, i, at=(60.0, 0.0), noise=noise); g = np.random.default_rng(i); n = [0, 0, 0, 0, 0]; old = r.kf.correct
                def correct(t, xy, *a, r=r, n=n, old=old):
                    was = r.kf._m[K.COUNT]; old(t, xy, *a); n[0] += 1; miss = r.kf._m[K.COUNT] == was; n[1] += miss; n[2] = n[2] + 1 if miss else 0; n[3] = max(n[3], n[2])
                r.kf.correct = correct
                for k in range(8): r.run(1.2); r.law.set_target(g.uniform(-60, 60, 2))
                share.append(n[1] / n[0]); most = max(most, n[3])
            print(f"sigma {noise} {grp:8s} frames passed over: median {100*np.median(share):.2f} % worst {100*max(share):.2f} %, most in a row {most}", flush=True)
if __name__ == "__main__":
    if NEW and len(sys.argv) < 2: passed()
    for s1 in (0.6, 1.5, 3.0): c.case(f"sigma 0.15, at once {s1}, moves", rises(s1, moves=True)); c.case(f"sigma 0.15, at once {s1}, rest", rises(s1))
    for sh, run in ((0.05, 3), (0.15, 3), (0.3, 5)): c.case(f"{100*sh:.0f} % find a spot, {run} in a row", spot(sh, run))
    for v in (100, 300, 500): c.case(f"hit at {v}, lies", hit(v, True)); c.case(f"hit at {v}, on its way", hit(v, False))
    for step, every in ((0, 0.1), (2, 0.1), (2, 0.3)): c.case(f"told every {every} s, {step} mm beside", nags(step, every))
    c.case("carried 50 mm along and let go", carried)
