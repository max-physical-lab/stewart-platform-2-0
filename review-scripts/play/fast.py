"""Thousands of interrupted runs of mode F on a point ball: the hub's own Balance, Play, estimator and law, bound to the machine's crank; ticks of 800 Hz that
come late, a camera that is late and noisy, a rail that holds the ball, hands that take it. What is told to the plate goes through the host's IK and is
read as the guard reads it. fast.py OUT RUNS [FIRST]"""
import json, math, sys, traceback
from concurrent.futures import ProcessPoolExecutor
from types import SimpleNamespace
import numpy as np
from control.balancer import Balancer, ControlSpec
from control.balltests import LEVELS, program
from control.estimator import ball_accel
from host.safety.accel import A_PLAN, guard_readings
from host.session.ballplay import Play, check
from host.session.modes import Balance
from hw.ball import BALLS
from hw.camera import Camera, Frame
from plant.ballbody import pivot
from plant.plant import Plant
from kin.tilt import TiltCone
BALL = BALLS["tennis"]; M = {}
RAIL = 120.0
import os
ONLY = json.loads(os.environ.get("ONLY", "[]"))

def machine():
    if not M:
        p = Plant(BALL); from host.session.host import Host
        from host.session.simtrial import _planner
        M.update(p=p, ik=Host(p.rig).ik, home=np.array(p.home, float), cone=p.tilt_cap() if False else __import__("evals.perturb", fromlist=["x"]).tilt_cap(p, BALL), pivot=pivot(p), cam=Camera(p.rig), v=_planner(p.rig).crank_speed_max)
    return M

def one(seed):
    try: return run(seed)
    except Exception: return {"seed": seed, "error": traceback.format_exc()[-700:]}

def run(seed):
    m = machine(); rng = np.random.default_rng([seed, 5])
    test = f"F{seed % 17 + 1}"; prog = program(test, seed // 17); path = prog.path
    law = Balancer(BALL.k, m["pivot"], m["cone"], ControlSpec(), lag=float(rng.uniform(.01, .04)))
    law.bound(m["ik"], m["home"], A_PLAN, m["v"])
    kind = ["none", "target", "end", "lost", "far", "held", "rail"][int(rng.integers(7))]
    # a moment on the path, half of them close to a turn of it
    ev = [0, path.ramp, path.duration - path.ramp, path.duration, *(c.at for c in path.changes), *(k.at for k in path.kicks)]
    s = float(rng.uniform(0, 24)) if rng.random() < .5 else float(rng.choice(ev) + rng.uniform(-.7, .3))
    s = min(max(s, 0.0), 23.99); last = float(rng.choice([.1, .3, .6, 2.0]))
    stalls = float(rng.choice([0, 1 / 800, 1 / 100]))
    bal = Balance(law, BALL.k, BALL.radius_mm, m["cam"], lag=law.lag, log=False, base=m["home"])
    host = SimpleNamespace(setpoint=m["home"].copy(), belief=lambda t: (np.eye(3), m["cam"].center.copy()))
    t0, told, orders = [], [], []
    check(prog, law)
    bal.play = Play(prog, law, t0.append, lambda x, y: None, lambda t, v: told.append((t, *v)))
    t, p, v, a = 0.0, rng.uniform(-40, 40, 2), np.zeros(2), np.zeros(2)
    lean, late = rng.uniform(-80, 80, 2), law.lag; tilt = m["home"].copy(); next_frame, frames, rows, sat, ends, did, off = 0.0, [], [], 0.0, None, False, []; mu, at_rail, touched = float(rng.choice([.05, .2, .5])), 0.0, 0.0
    while True:
        dt = 1 / 800 * (1 + rng.uniform(-.2, .2)) + (float(rng.choice([.003, .01, .03, .07, .15])) if rng.random() < stalls / 2.5 else 0.0)
        # the ball under the plate as it was asked, through the drives' lag; steps of 5 ms at most
        n = math.ceil(dt / .005)
        for i in range(n):
            h = dt / n; tilt = tilt + (host.setpoint - tilt) * (1 - math.exp(-h / late)); acc = ball_accel(tilt - m["home"], BALL.k) + lean
            v = v + acc * h; sp = math.hypot(*v); v = v * max(0, 1 - 113 * h / sp) if sp else v; p = p + v * h
            if (r := math.hypot(*p)) > RAIL and p[0] < 500:
                u = p / r; p = u * RAIL; w = np.array([-u[1], u[0]]); vn, vt = max(float(v @ u), 0.0), float(v @ w); at_rail += h
                vt = math.copysign(max(abs(vt) - mu * (1.3 * vn + vt * vt / RAIL * h), 0), vt); v = vt * w + (min(float(v @ u), 0.0) - .3 * vn) * u
        t += dt; tau = t - t0[0] if t0 else -1.0
        if t0 and tau >= s and kind != "none" and not did:
            did, since = True, t
            if kind == "target": law.set_target(rng.uniform(-70, 70, 2))
            if kind == "end": bal.end()
            if kind == "far": g = law.goal(t); p, v = (-g / max(math.hypot(*g), 1) * 100, np.zeros(2))
            if kind == "rail": v = v + 900 * (lambda b: np.array([math.cos(b), math.sin(b)]))(rng.uniform(0, 6.283))
        hidden = did and kind == "lost" and t - since < last
        if did and kind == "lost" and hidden: p = np.array([999.0, 0]); v[:] = 0; again = True
        elif did and kind == "lost" and p[0] > 500: g = law.goal(t); p, v = -g * .9, np.zeros(2)
        if did and kind == "held" and t - since < last: v = np.zeros(2); p = off[-1] if off else p; off = [p]
        if t >= next_frame:
            next_frame = max(next_frame + 1 / 120, t)
            if not hidden:
                at = m["cam"].center + np.array([*p, m["cam"].plate_top + BALL.radius_mm])
                frames.append((t, m["cam"].project(at, np.eye(3)) + rng.normal(0, .4, 2), m["cam"].diameter(at, np.eye(3), BALL.radius_mm)))
        while frames and frames[0][0] <= t - .012:
            ft, px, d = frames.pop(0); bal.frame(Frame(ft, t, px, np.zeros(2), d_px=d), host)
        a0 = law.a.copy(); rate = law.rate_at(math.hypot(*a0), min(dt, 1 / law.omega))
        host.setpoint = bal.pose(t, host); rows.append((t, *law.a, rate, dt, *host.setpoint))
        if t0 and tau >= 24 and not bal.ending: bal.end(); ends = t
        if t0 and tau >= 24 and bal.levelled: break
        if (not t0 and t > 12) or tau > 34: break
        if bal.ending and bal.levelled and kind == "end": break
    r = np.array(rows); t_, A, rate, dt = r[:, 0], r[:, 1:3], r[:, 3], r[:, 4]
    w = np.zeros_like(A); w[1:] = np.diff(A, axis=0) / dt[1:, None]; sp = np.hypot(*w.T)
    acc = np.zeros(len(A)); acc[1:] = np.hypot(*np.diff(w, axis=0).T) / ((dt[1:] + dt[:-1]) / 2)
    q, prev, ok = [], None, True
    out, okk = m["ik"].reach_many(r[:, 5:11]); ok = bool(okk.all())
    V, G = guard_readings(t_, out); g = G.max(1); w0 = 2 * law.omega * float(law.limits.rate[0])
    reg = np.r_[False, (dt[1:] < 2e-3) & (dt[:-1] < 2e-3)]
    lim = [k for k in path.kicks if (kind not in ("end",) or k.at < s - .2)]
    lagk = [x[0] - t0[0] - k.at for x, k in zip(told, path.kicks)] if t0 else []
    sat = float(dt[(sp > .99 * rate)].sum()); res = dict(seed=seed, test=test, kind=kind, s=round(s, 3), last=last, stalls=stalls, started=bool(t0), tilt=float(np.hypot(*A.T).max() / law.a_cap), rate=float((sp / rate).max()),
        acc_reg=float(acc[reg].max() / w0), acc_all=float(acc.max() / (2 * w0)), crank_a=float(g.max()), crank_v=float(V.max()), at=float(t_[2:][g.argmax()] - (t0[0] if t0 else 0)), reach=ok,
        kicks=len(path.kicks), told=len(told), told_right=[x[1:] for x in told] == [(k.vx, k.vy) for k in path.kicks][:len(told)], told_late=max(lagk, default=0.0), told_early=min(lagk, default=0.0), max_dt=float(dt.max()),
        levelled=bool(bal.levelled), end_r=float(math.hypot(*p)), end_v=float(math.hypot(*v)), mu=mu, rail_s=round(at_rail, 2), sat_s=round(sat, 2), off_level_mm_s2=float(math.hypot(*(law.a + lean))), learnt_off=float(math.hypot(*(bal.lean - lean))), true_lean=float(math.hypot(*lean)), took=round(t - t0[0] - (s if kind == 'end' and s < 24 else 24), 2) if t0 else None)
    return res

if __name__ == "__main__":
    first = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    with ProcessPoolExecutor(int(sys.argv[4]) if len(sys.argv) > 4 else 4) as ex, open(sys.argv[1], "w") as f:
        for o in ex.map(one, ONLY or range(first, first + int(sys.argv[2]))): print(json.dumps(o), file=f, flush=True)
