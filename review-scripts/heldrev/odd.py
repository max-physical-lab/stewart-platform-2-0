import sys; import cases as c
from loop import *
def mk(mm, every=None, share=None, n0=0.25):
    def f(b, i):
        g = np.random.default_rng([i, 5]); r = Run(b, i, at=(60.0, 0.0), noise=n0)
        def see(t, xy, n):
            bad = t > 1 and (n % every == 0 if every else g.random() < share); a = g.uniform(0, 2 * math.pi)
            return [(t, xy + (mm * np.array([math.cos(a), math.sin(a)]) if bad else 0))]
        r.see = see; r.run(8.0); return r.rails, c.far(r.a(), 3, 8)
    return f
if __name__ == "__main__": c.case("sigma 0.25, none odd", mk(0, 10**9))
for mm in (3, 8, 20) if __name__ == "__main__" else ():
    for e in (20, 5, 3, 2): c.case(f"one frame in {e} off {mm} mm", mk(mm, every=e))
    c.case(f"10 % of frames, at random, off {mm}", mk(mm, share=0.1))
