"""The box (tests/ball_box.py): what is learnt, how fast, and how close the ball stays."""
import math, numpy as np, time
from control.estimator import BallKF, KFSpec
from control.reference import path
from tests.ball_box import DT, K, run, toward
OFF = KFSpec(roll_max=0.0, answer_max=0.0)
def one(name, way, late, roll, answer, lean):
    out = []
    for spec in (OFF, KFSpec()):
        kf = BallKF(K, spec); seen = []; st = kf.state
        def state(kf=kf, st=st, seen=seen): seen.append(kf.fit.now); return st()
        kf.state = state; t0 = time.time()
        p, b, a = run(way.duration, path=way, kf=kf, late=late, roll=roll, answer=answer, load=lambda t: lean * toward(100)); el = time.time() - t0
        e = np.hypot(*(p - way.at(np.arange(len(p)) * DT)[0]).T); m = round(4 / DT)
        out.append((math.sqrt((e[m:-m // 3] ** 2).mean()), e[:m].max(), e[m:-m // 3].max(), el))
    f = lambda T: seen[min(int(2 * T / DT), len(seen) - 1)]
    print(f"{name:14s} late {late:.3f} roll {roll:3.0f} answer {answer:.2f} lean {lean:3.0f} | today {out[0][0]:5.2f} {out[0][1]:5.1f} {out[0][2]:5.1f} | learnt {out[1][0]:5.2f} {out[1][1]:5.1f} {out[1][2]:5.1f} | " + "  ".join(f"{T}s {f(T).roll:.0f}±{f(T).roll_sd:.0f} {f(T).answer:.2f}±{f(T).answer_sd:.2f} L{np.hypot(*f(T).level):.0f}±{f(T).level_sd:.0f}" for T in (1, 1.5, 2, 3, 5, 9)) + f" | {out[0][3]:.1f} {out[1][3]:.1f} s", flush=True)
for name, way in (("F4ish", path("circle", 60.0, 3.0, 1.5, 12.0)), ("F6ish", path("circle", 60.0, 1.8, 2.0, 12.0)), ("eight", path("figure8", 80.0, 4.0, 1.5, 12.0)), ("fast", path("circle", 90.0, 2.2, 1.5, 12.0))):
    for late in (0.0, 0.015, 0.04):
        for roll, answer, lean in ((113, 1.0, 0), (113, 0.74, 100), (300, 1.0, 100), (30, 1.1, 0)): one(name, way, late, roll, answer, lean)
