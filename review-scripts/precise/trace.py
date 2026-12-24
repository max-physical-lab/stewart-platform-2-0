"""How the learning goes while a path grows: python trace.py TEST TRUTH SEED T1 (lab)"""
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
test, truth, seed, t1 = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4]); ball = resolve(truth)
print("true", round(9806.65 / (1 + ball.k) * ball.roll / ball.radius), round(1.55 / (1 + ball.k) - 1, 2))
for name, opt in (("today", {"roll_max": 0.0, "gain_max": 0.0}), ("both", {}), ("known", None)):
    keep = []
    class KF(BallKF):
        def _learn(s, x, a, dt):
            if opt is None: s.learnt = 9806.65 / (1 + ball.k) * ball.roll / ball.radius, 1.55 / (1 + ball.k) - 1
            else: super()._learn(x, a, dt)
        def predict(s, t, a, rolls=False): super().predict(t, a, rolls); keep.append((t, *s.learnt, *(s.x[:, 2] if s.x is not None else (0, 0))))
    modes.BallKF = lambda k, spec: KF(k, dataclasses.replace(spec, **(opt or {}))); laws = []
    def pol(n, plant, c, cone):
        L = Balancer(n.k, pivot(plant), cone, c, lag=lag("tennis")); sp = L.set_path
        def set_path(p, t0): L.began = t0; sp(p, t0)
        L.set_path = set_path; laws.append(L); return L
    level, camera = draw(seed); p = program(test, seed)
    _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=seed, truth=ball, policy=pol)
    print("=====", name, said(verdict(p, log))[:160]); K = np.array(keep); K = K[K[:, 0] >= laws[-1].began]; tk = K[:, 0] - laws[-1].began
    t = log["t"] - log["began"]; r, rd, rdd = p.path.at(t); e = log["pos"] - r; d = np.hypot(*e.T)
    for x in np.arange(0.4, t1, 0.12):
        i, j = int(np.searchsorted(t, x)), int(np.searchsorted(tk, x))
        if i >= len(t) or j >= len(tk): break
        print(f"{x:5.2f} at {np.hypot(*log['pos'][i]):5.1f} of {np.hypot(*r[i]):5.1f} off {d[i]:5.1f} | v {np.hypot(*log['vel'][i]):4.0f} of {np.hypot(*rd[i]):4.0f} | a {np.hypot(*rdd[i]):4.0f} tilt {np.hypot(*log['cmd'][i][:2]) if log['cmd'].ndim > 1 else 0:5.1f} | learnt {K[j, 1]:4.0f} {K[j, 2]:5.2f} | rest {np.hypot(K[j, 3], K[j, 4]):4.0f}")
