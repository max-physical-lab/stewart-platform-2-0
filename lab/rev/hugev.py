import time; from loop import *
from tests.estimates import ball_at
for v in (900.0, 1500.0, 3000.0, 3e4, 3e5, 3e8):
    for pos in ((60.0, 0.0), (1500.0, 0.0), (1.6e8, 0.0)):
        l = law(); t = 0.0
        try:
            for i in range(5): l(t, ball_at(pos=(60, 0), drag=100.0)); t += 0.005
            l.set_target([-50, 20]); a = time.perf_counter()
            for i in range(50): p = l(t, ball_at(pos=pos, vel=(v, 10.0), drag=100.0)); assert np.isfinite(p).all(); t += 0.005
            print(v, pos, "ok, way", None if l.way is None else f"{l.way.duration:.3g} s", f"{1e3*(time.perf_counter()-a):.1f} ms")
        except Exception as e: print(v, pos, "RAISES", type(e).__name__, str(e)[:160])
