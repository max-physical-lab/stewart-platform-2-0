"""What happens at a turn back (F11): the ball along the way it goes, with nothing learnt and learnt (lab). python f11.py TEST SEED [T0 T1]"""
import sys, dataclasses, math, numpy as np
from control.balancer import Balancer
from control.balltests import program
from control.estimator import BallKF
from evals.balltests import draw, verdict
from evals.scenarios import run
from host.base.balljudge import said
from host.session import modes
from host.session.simtrial import lag
from hw.ballsample import resolve
from plant.ballbody import pivot
test, seed = sys.argv[1], int(sys.argv[2]); span = [float(x) for x in sys.argv[3:5]]
for name, opt in (("today", {"roll_max": 0.0}), ("learnt", {})):
    keep = []
    class KF(BallKF):
        def predict(s, t, a, rolls=False): super().predict(t, a, rolls); keep.append((t, s.roll, s.told))
    modes.BallKF = lambda k, spec: KF(k, dataclasses.replace(spec, **opt)); laws = []
    def pol(n, plant, c, cone): laws.append(Balancer(n.k, pivot(plant), cone, c, lag=lag("tennis"))); return laws[-1]
    level, camera = draw(seed); p = program(test, seed)
    _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=seed, truth=resolve("tennis"), policy=pol)
    v = verdict(p, log); print("=====", name, said(v)[:200], "changes", [(c.at, c.over) for c in p.path.changes][:4])
    t = log["t"] - log["began"]; r, rd, rdd = p.path.at(t); e = log["pos"] - r; d = np.hypot(*e.T)
    for c in p.path.changes[:4] if not span else [None]:
        a, b = (c.at - .5, c.at + 1.0) if c else span
        w = (t >= a) & (t <= b); n = int(np.argmax(d * w)); print(f"change {c.at if c else ''}: most {d[n]:.1f} mm at {t[n]:.2f}")
        for i in np.flatnonzero(w)[:: max(1, int(w.sum() / 26))]:
            u = rdd[i] / max(np.hypot(*rdd[i]), 1e-9)  # along the asked acceleration
            print(f"{t[i]:6.2f} want v {np.hypot(*rd[i]):4.0f} is {np.hypot(*log['vel'][i]):4.0f} est {np.hypot(*log['est_vel'][i]):4.0f} | off {d[i]:5.1f} along a {e[i] @ u:6.1f} | a {np.hypot(*rdd[i]):5.0f} bias.a {log['bias'][i] @ u:6.0f}")
