"""The camera finds other things, somewhere else in each frame, for a while: how the ball does then and how long the filter takes the camera for worse than it is."""
import sys; import cases as c
from loop import *
c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] * 2 + [f"rand{i}" for i in range(12)]
SIG = []
def ghost(T, share=1.0, t0=2.0, every=None):
    def f(b, i):
        r = Run(b, i, at=(60.0, 0.0)); g = np.random.default_rng([i, 21])
        def see(t, xy, n):
            on = t0 <= t < t0 + T or (every and t >= t0 and (t - t0) % every < T)
            return [(t, g.uniform(-85, 85, 2) if on and g.random() < share else xy)]
        r.see = see; r.run(1.7); k = 0
        if NEW:
            from control import kfkernel as K
        while r.t < 10.0:
            r.law.set_target(g.uniform(-60, 60, 2) if r.t < 7 else [0, 0]); r.run(0.9)
            if NEW and r.t < t0 + T + 1.2 and r.t > t0 + T: SIG.append(math.sqrt(r.kf._m[K.NOISE]))
        q = r.a(); return r.rails, c.far(q, 9, 10.5)
    return f
for T in (0.05, 0.1, 0.2, 0.5, 1.0):
    SIG.clear(); c.case(f"finds others for {T} s, once", ghost(T))
    if SIG: print(f"     sigma up to 1.2 s after: median {np.median(SIG):.2f} worst {max(SIG):.2f} mm", flush=True)
SIG.clear(); c.case("finds others for 0.1 s of each second", ghost(0.1, every=1.0))
SIG.clear(); c.case("half the frames for 1 s", ghost(1.0, share=0.5))
if SIG: print(f"     sigma up to 1.2 s after: median {np.median(SIG):.2f} worst {max(SIG):.2f} mm", flush=True)
