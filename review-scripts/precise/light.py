"""The loop without the machine: ball (Coulomb rolling resistance, breakaway), a plate a pure delay behind, camera, filter, law. python light.py"""
import sys, os, math, pickle, json, time, numpy as np
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D)
from control.balancer import ControlSpec, Balancer
from control.balltests import program, TESTS
from control.estimator import KFSpec, BallKF
import roll
L = pickle.load(open(os.path.join(D, "limits.pkl"), "rb"))
HZ = 800.0
def run(p, opt=None, late=0.0, rho=113.0, gain=0.0, lean=(60.0, -40.0), seed=0, lag=0.0054, hold=450.0, noise=0.4, cam=0.02, secs=None):
    """rms, largest distance (mm) off the path from 1 s after its start, and what was learnt; opt None: the law and the filter of today"""
    kf = BallKF(.55, KFSpec(meas_mm=.5)) if opt is None else type("K", (roll.RollKF,), {"opt": {**roll.OPT, **opt}})(.55, KFSpec(meas_mm=.5))
    law = (Balancer if opt is None else type("L", (roll.RollLaw,), {"opt": {**roll.OPT, **opt}}))(.55, (0, 0, 94.9), 21.2, ControlSpec(), lag=lag)
    law.shape(L.omega, L.w_cap); law.limits = L
    rng = np.random.default_rng(seed); dt = 1 / HZ; x = np.zeros(2); v = np.zeros(2); lean = np.asarray(lean, float); lay = 0.0
    n = round((secs or p.duration) * HZ); q = [np.zeros(2)] * (1 + round((late + lag) * HZ)); off = []; frames = []; nf = 0.0; a_last = np.zeros(2); TH = []
    R = None; stuck = True
    t0 = 1.0
    for i in range(round((t0 + p.duration) * HZ)):
        t = i * dt
        while frames and frames[0][0] <= t: r_, te, z = frames.pop(0); kf.correct(te, z)
        kf.predict(t, a_last)
        if t >= nf: frames.append((t + cam, t, x + rng.normal(0, noise, 2))); nf += 1 / 60
        if i == round(t0 * HZ): law.set_path(p, t)
        est = kf.state(); law(t, est); a_last = law.a.copy(); q.append(law.a.copy()); a = q.pop(0)
        if t >= t0: off.append(math.hypot(*(x - p.at(t - t0)[0]))); 
        if i % 400 == 0 and opt is not None: TH.append(kf.th.copy())
        if off and off[-1] > 124: break
        f = a * (1 + gain) + lean; s = math.hypot(*v)
        if stuck and math.hypot(*f) < hold: v = np.zeros(2); continue
        stuck = False; g = f - (v / s * rho if s > 1e-6 else 0)
        w = v + g * dt
        if s > 1e-6 and w @ v < 0 and math.hypot(*f) < rho: w = np.zeros(2); stuck = True
        v = w; x = x + v * dt
    o = np.array(off); return dict(rms=round(float(np.sqrt(np.mean(o[1:] ** 2))), 1), max=round(float(o.max()), 1), th=[[round(float(z), 3) for z in y] for y in TH[-1:]], ran=round(len(o) * dt, 1))
