"""One closed loop of the tree on PYTHONPATH: its filter and law, bound to the crank, on a plate that lags and the ball of the author's ballsim. mm, s."""
import math, os, pickle, sys
from collections import deque
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
import ballsim
from control.balancer import Balancer
from control.ballgate import BallGate
from control.estimator import BallKF
from host.safety.accel import A_PLAN, V_BALANCE
from kin.crank import CrankIK
from plant.ballbody import pivot
from plant.plant import Plant
BALLS = pickle.load(open(Path(__file__).parent / "balls.pkl", "rb"))
import control.kfkernel; NEW = hasattr(control.kfkernel, "holds")
G, LOST, RAIL = 9806.65, 0.5, 120.0
_plant = None

def law(lag=0.0054):
    global _plant
    if _plant is None:
        p = Plant("tennis"); _plant = p, CrankIK(p.rig)
    p, ik = _plant
    b = Balancer(p.ball.k, pivot(p), p.tilt_cap, lag=lag); b.bound(ik, p.home, A_PLAN, V_BALANCE); b.warm()
    return b

class Run:
    def __init__(s, ball="tennis0", seed=0, at=(0.0, 0.0), v=(0.0, 0.0), noise=0.15, lean=(100.0, -60.0), known=False, kf=None):
        s.law = law(); s.kn = s.law.k; s.k, s.r, s.P, s.waves = BALLS[ball]
        if known: s.law.k = s.kn = s.k
        s.kf = BallKF(s.kn) if kf is None else BallKF(s.kn, kf); s._new = lambda: BallKF(s.kn) if kf is None else BallKF(s.kn, kf)
        s.x = ballsim.start(*at, seed); s.x[2:4] = v
        if np.hypot(*v) > 0: s.x[16] = 0.0
        s.rng = np.random.default_rng([seed, 3]); s.noise, s.lean = noise, np.array(lean, float)
        s.t, s.n = 0.0, 0
        s.told, s.plate = np.zeros(2), np.zeros(2); s.exp = np.zeros(2)
        s.cmds = deque([(-1.0, np.zeros(2))]); s.frames = deque(); s.next = 0.0; s.nshot = 0
        s.blind = lambda t: False; s.held = None; s.see = lambda t, xy, n: [(t, xy)]; s.lat = 0.025
        s.learn, s.learnt = np.zeros(2), 2.0; s.rows, s.rails, s.stall = [], 0, None
        s.gate = BallGate()
    def restart(s):
        if hasattr(s.kf, "restart"): s.kf.restart()
        else: t = s.kf.t; s.kf = s._new(); s.kf.predict(t, s.exp)
    def host(s, dt):
        t = s.t
        while s.frames and s.frames[0][0] <= t:
            _, te, xy = s.frames.popleft()
            if te <= s.kf.t + 1e-12 and (got := s.gate.judge(te, xy, 0.0)) in ("track", "new"):
                if got == "new": s.restart()
                s.kf.correct(te, np.array(xy, float))
        s.kf.predict(t, s.exp)
        s.exp = s.exp + (s.told - s.exp) * (1 - math.exp(-dt / 0.004)) if dt > 0 else s.exp
        if s.kf.x is not None and t - s.kf.seen > LOST:
            s.restart()
        e = s.kf.state()
        if not NEW:
            if e["ok"]:
                b = e["bias"]; s.learnt = min(s.learnt + dt, 8.0)
                b = b * min(1.0, 300.0 / max(math.hypot(*b), 1e-9)); s.learn = s.learn + (b - s.learn) * min(1.0, dt / s.learnt)
            else: e = {"ok": False, "bias": s.learn}
        s.law(t, e); s.cmds.append((t, s.law.a.copy()))
        s.rows.append((t, *s.x[:4], *s.law.a, *s.plate, *(np.concatenate([e["pos"], e["vel"]]) if e["ok"] else [np.nan]*4), float(e.get("lies", False)), s.law.push if NEW else 0.0, *(e.get("pull", e.get("bias", [np.nan]*2))), e.get("drag", np.nan)))
    def run(s, secs, each=None):
        end = s.t + secs; last = s.t
        while s.t < end - 1e-9:
            if s.n % 4 == 0 and not (s.stall and s.stall(s.t)):
                if each: each(s)
                s.host(s.t - last); last = s.t
            if s.t >= s.next:  # exposure
                s.next += 1 / 124; s.nshot += 1
                if not s.blind(s.t):
                    for te, xy in s.see(s.t, s.x[:2] + s.rng.normal(0, s.noise, 2), s.nshot): s.frames.append((s.t + s.lat, te, xy))
            h = 1 / 800
            while len(s.cmds) > 1 and s.cmds[1][0] <= s.t - 0.003: s.cmds.popleft()
            s.told = s.told + (s.cmds[0][1] - s.told) * (1 - math.exp(-h * 135))
            s.plate = s.plate + (s.told - s.plate) * (1 - math.exp(-h / 0.004))
            slope = ((s.plate + s.lean) * (1 + s.kn)) / G
            if s.held is not None and s.held(s.t):
                s.x[2:4] = 0.0; s.x[14:16] = s.x[:2]; s.x[17:] = np.tile(s.x[:2], 2)
            else:
                ballsim.step(s.x, s.P, s.waves, slope[0], slope[1], 0.0, 0.0, h, 1)
            d = math.hypot(s.x[0], s.x[1])
            if d > RAIL:
                u = s.x[:2] / d; vn = float(s.x[2:4] @ u); s.x[:2] = u * RAIL
                if vn > 0:
                    if vn > 10: s.rails += 1
                    s.x[2:4] = s.x[2:4] - 1.3 * vn * u
            s.t += h; s.n += 1
        return s
    def a(s): return np.array(s.rows)
