"""PROBE (review of law-next). One frame that has the ball a few mm beside itself, and then none for a while (a hand or a glare that covers it): what the plate
and the ball do. And the other way round: a ball that is really hit, seen once, then hidden. FIX=1: a hit that no second frame speaks for within two frames'
time is forgotten. hide.py"""
import os, sys, math
sys.argv = sys.argv[:1]
import numpy as np
from concurrent.futures import ProcessPoolExecutor
from loop import *
from control import kfkernel
from control.estimator import BallKF as KF
L = 6327.0 * math.sin(math.radians(2.1))
if os.environ.get("FIX"):
    was_c, was_p = KF.correct, KF.predict
    def correct(s, t, xy, blur=0.0):
        n = s.seen
        was_c(s, t, xy, blur)
        if s.seen != n: s.told_at = s.t
    def predict(s, t, a):
        was_p(s, t, a)
        if s._hit and t - s.told_at > 2 / 120:
            s._hit = False; s.x = s._x.copy()
            if s._m[kfkernel.LIES] == 0: kfkernel.on(s.x, np.array(s._in).reshape(-1, 4), s._at, s._s)
    KF.correct, KF.predict = correct, predict
B = [f"tennis{i}" for i in range(8)] * 3 + ["golf", "pingpong"] * 4 + [f"rand{i}" for i in range(32)]
def one(a):
    (where, d, D), i = a; g = np.random.default_rng([i, 31]); u, w = g.uniform(0, 2 * math.pi, 2)
    rest = where != "moving"
    r = Run(B[i], i, at=(0.0, 0.0) if rest else (60.0, 0.0), noise=0.15, lean=(L * math.cos(u), L * math.sin(u)))
    r.run(3.0 if rest else 0.5); t0 = r.t; st = {"k": 0}; way = np.array([math.cos(w), math.sin(w)])
    if where == "hit": r.x[2:4] = d * way; r.x[16] = 0.0
    def see(t, xy, n):
        st["k"] += 1
        return [(t, xy + (d * way if st["k"] == 1 and where != "hit" else 0))]
    r.see = see; r.blind = lambda t: st["k"] >= 1 and t < t0 + D
    lay = float(r.kf.state().get("lies", False))
    r.run(4.0); q = r.a(); k0 = np.searchsorted(q[:, 0], t0) - 1; m = q[:, 0] > t0; p = q[k0]
    tilt = np.degrees(np.hypot(q[m, 5] - p[5], q[m, 6] - p[6]) * 1.55 / G)[: int(200 * (D + 0.15))]
    off = np.hypot(q[m, 1] - (p[1] if rest else 0), q[m, 2] - (p[2] if rest else 0))
    est = np.nanmax(np.hypot(q[m, 9] - q[m, 1], q[m, 10] - q[m, 2])[: int(200 * D) + 8])
    return r.rails > 0, float(tilt.max()), float(off[: 400].max()), float(est), lay
C = [(w, d, D) for w in ("rest", "moving") for d in (4.0, 8.0, 14.0) for D in (0.0, 0.1, 0.2, 0.4)] + [("hit", v, D) for v in (200.0, 300.0) for D in (0.0, 0.1, 0.2, 0.4)]
if __name__ == "__main__":
    print(f"fix {os.environ.get('FIX', '-')}: runs with a rail contact | the plate goes from where it was by (deg: median, worst) | the ball from its place, moving: from its target (mm: median, worst) | the estimate off it (mm: median, worst) | it lay")
    with ProcessPoolExecutor(4) as p:
        for c in C:
            x = np.array(list(p.map(one, [(c, i) for i in range(len(B))], chunksize=4)), float)
            for n, lo, hi in (("tennis", 0, 24), ("golfpp", 24, 32), ("rand", 32, 64)):
                y = x[lo:hi]; md = lambda j: f"{np.median(y[:, j]):5.1f} {y[:, j].max():6.1f}"
                print(f"{c[0]:6s} {c[1]:4.0f} hidden {c[2]:3.1f} s {n:6s} rail {int(y[:, 0].sum()):2d}/{hi - lo} | {md(1)} | {md(2)} | {md(3)} | {int(y[:, 4].sum())}", flush=True)
