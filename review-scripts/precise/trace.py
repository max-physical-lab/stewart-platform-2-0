"""How the learning goes while a path grows: python trace.py TEST TRUTH SEED T1 [variants] (lab)"""
import sys, dataclasses, math, numpy as np
from control.balancer import Balancer
from control.ballfit import UNKNOWN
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
R, A = 9806.65 / (1 + ball.k) * ball.roll / ball.radius, 1.55 / (1 + ball.k)
print("true", round(R), round(A, 2))
for name, opt in (("today", {"roll_max": 0.0, "answer_max": 0.0}), ("learnt", {}), ("known", None)):
    if len(sys.argv) > 5 and name not in sys.argv[5:]: continue
    class KF(BallKF):
        def __init__(s, k, spec):
            super().__init__(k, spec)
            if opt is None: s.fit.now = UNKNOWN._replace(roll=R, answer=A)
        def _learn(s, dt):
            if opt is not None: super()._learn(dt)
        def restart(s):
            super().restart()
            if opt is None: s.fit.now = UNKNOWN._replace(roll=R, answer=A)
    modes.BallKF = lambda k, spec: KF(k, dataclasses.replace(spec, **(opt or {}))); laws, keep = [], []
    class Law(Balancer):
        def set_path(L, p, t0): L.began = t0; laws.append(L); super().set_path(p, t0)
        def __call__(L, t, est):
            out = super().__call__(t, est)
            if est["ok"]:
                r = L.rate_at(math.hypot(*L.a), 1.25e-3); g = L.goal(t); f = est["fit"]
                keep.append((t, *est["pos"], *est["vel"], *est["bias"], *L.a, math.hypot(*L.w), r, f.roll, f.answer, *g))
            return out
    def pol(n, plant, c, cone): return Law(n.k, pivot(plant), cone, c, lag=lag("tennis"))
    level, camera = draw(seed); p = program(test, seed)
    _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=seed, truth=ball, policy=pol)
    print("=====", name, said(verdict(p, log))[:200], "cap", round(laws[-1].a_cap), "w_cap", round(laws[-1].w_cap)); K = np.array(keep); K = K[K[:, 0] >= laws[-1].began]; tk = K[:, 0] - laws[-1].began
    for x in np.arange(0.4, t1, 0.12):
        j = int(np.searchsorted(tk, x))
        if j >= len(tk): break
        k = K[j]; q, qd, qdd = p.path.at(x); e = k[1:3] - q; n = q / max(np.hypot(*q), 1e-9); tg = np.array([-n[1], n[0]]); tg = tg if tg @ qd > 0 else -tg
        w = K[max(j - 48, 0):j + 48]
        goff = math.hypot(k[1] - k[13], k[2] - k[14]); print(f"{x:5.2f} goal {goff:5.1f} r {np.hypot(*k[1:3]):5.1f} of {np.hypot(*q):5.1f} out {e @ n:6.1f} along {e @ tg:6.1f} | v {np.hypot(*k[3:5]):4.0f} of {np.hypot(*qd):4.0f} | bias {np.hypot(*k[5:7]):4.0f} | tilt {np.hypot(*k[7:9]):5.0f} of {np.hypot(*qdd):5.0f} rate {k[9]:5.0f} of {k[10]:5.0f}, at it {100 * np.mean(w[:, 9] > 0.98 * w[:, 10]):3.0f} % | learnt {k[11]:4.0f} {k[12]:5.2f}")
