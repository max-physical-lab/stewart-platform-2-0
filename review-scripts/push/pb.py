"""Light bench of the ball filter's variants: the host's own Balance, gate, camera model, filter and law over lite.py's plate and ball.
    cd .wt-push; PYTHONPATH=.:$S uv run python $S/pb.py JOBS.json -j 3 -o out.json
A job: {"case": name, "seed": n, "late": s, "kf": {...}, "ctl": {...}, "var": name of filters.py, ...case args}"""
import argparse, json, math, sys, time, os
from dataclasses import replace
from pathlib import Path
import numpy as np
import lite, filters
from late_plate import Late
from control.balancer import Balancer, ControlSpec
from control.estimator import KFSpec, BallKF
from core.units import G_MM
from evals.randomballs import draw
from evals.montecarlo import LEVEL
from host.machine.balllag import ball_lag
from host.rules.dynamics import model_for
from host.safety.accel import A_PLAN
from host.client.trials import disturbance
import host.session.modes as modes
from hw.ball import BALLS
from hw.ballsample import resolve
from hw.camera import CameraSpec
from kin.crank import CrankIK
RAIL = 120.0
GOLD = 137.508

class Plant(lite.LitePlant):
    grip = False
    top = None
    def tick(self, cmd):
        x = self.x.copy()
        super().tick(cmd)
        if self.grip: self.x, self.v, self.stuck = x, np.zeros(2), True

def setup(job):
    ball = job.get("ball", "tennis"); nominal = BALLS[ball]; seed = job["seed"]
    ms = json.loads(Path("web/assets/motion_space.json").read_text())["home"]
    home, cone = np.array(ms["pose"], float), job.get("cone", 19.511)
    tau = ball_lag(ball)
    level, cam = draw(seed) if job.get("draw", True) else ([0., 0.], CameraSpec())
    if job.get("cam"): cam = CameraSpec(**job["cam"])
    if "level" in job: level = job["level"]
    truth = resolve(job["truth"].format(seed=seed)) if job.get("truth") else nominal
    p = Plant(truth, home, cam, seed, tau, level)
    c = np.array([0., 0., p.plate_top + (1 + nominal.k) * nominal.radius_mm])
    law = filters.Law(nominal.k, c, cone, replace(ControlSpec(), **job.get("ctl", {})), lag=tau)
    law.bound(CrankIK(p.rig), home, A_PLAN, model_for(p.rig).crank_speed_max)
    law.ff = job.get("ff", 0.)
    if job.get("var"):
        KF = filters.make(job["var"], law)
    else: KF = BallKF
    modes.BallKF = KF
    host = lite.LiteHost(home, p.center)
    pol = Late(law, job["late"]) if job.get("late") else law
    mode = modes.Balance(pol, nominal.k, nominal.radius_mm, p.cam, replace(KFSpec(), **job.get("kf", {})), tau, base=home)
    trial = lite.LiteTrial(p, mode, host)
    trial.force = np.zeros(3)
    trial.runner.on_tick.append(lambda q: q.push.__setitem__(slice(None), trial.force))
    trial.advance(0.3)
    return trial, law, p, truth

def push(trial, p, when, deg, dv, hold=0.1):
    b = p.ball; F = b.mass * (1 + b.k) * dv / hold * 1e-3 * np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg)), 0.])
    trial.runner.at(when, lambda q: trial.force.__setitem__(slice(None), F))
    trial.runner.at(when + hold, lambda q: trial.force.__setitem__(slice(None), 0.))

def score(log, t0, back=(0., 0.), since=None):
    t = log["t"] - t0; r = np.hypot(*log["pos"].T); z = t >= 0
    hit = np.flatnonzero(z & (r >= RAIL)); d = np.hypot(*(log["pos"] - np.asarray(back)).T)
    since = 0. if since is None else since
    late = np.flatnonzero((t >= since) & (d > 20.)); n = len(t)
    back_s = (0. if not len(late) else float(t[late[-1] + 1] - since) if late[-1] + 1 < n else None)
    lost = bool(len(hit)) and r[z].max() > 140
    e = np.hypot(*log["est_vel"].T - log["vel"].T)
    return dict(contact=bool(len(hit)), far=round(float(min(r[z].max(), 150)), 1), back=None if lost else back_s and round(back_s, 3) if back_s is not None else None, end=round(float(np.median(d[t > t[-1] - .5])), 2),
                bias=round(float(np.nanmax(np.hypot(*log["bias"][z].T))), 0), verr=round(float(np.nanmax(e[z])), 0))

def cat(logs): return {k: np.concatenate([l[k] for l in logs]) for k in logs[0]}

def run(job):
    t_wall = time.time()
    if job.get("lev"): q = job["seed"] * 1.7; job = dict(job, level=[job["lev"] * math.cos(q), job["lev"] * math.sin(q)])  # the base's lean, any way
    trial, law, p, truth = setup(job); case, seed = job["case"], job["seed"]; out = {k: v for k, v in job.items()}
    if case == "S":  # the ball found at rest 60 mm out on a base that leans by `lev` deg: how soon the bias holds the lean
        a = math.radians(seed * GOLD); T = p.t; p.place_ball((60 * math.cos(a), 60 * math.sin(a))); L = trial.advance(6.); out.update(score(L, T)); t = L["t"] - T; d = np.hypot(*L["pos"].T); late = np.flatnonzero(d > 10)
        from control.estimator import ball_accel
        lv = np.array([0, 0, 0, *job["level"], 0.]); home = L["cmd"][0]; true = ball_accel(home + lv, law.k) - ball_accel(home, law.k); e = np.hypot(*(L["bias"] - true).T)
        out["back10"] = round(float(t[late[-1]]), 3) if late[-1] < len(t) - 1 else None; out["true"] = round(float(np.hypot(*true))); out["berr"] = [round(float(np.nanmedian(e[np.abs(t - x) < .1]))) for x in (.3, .5, 1., 2., 4., 5.8)]; out["wall"] = round(time.time() - t_wall, 1); return out
    p.place_ball((0, 0)); logs = [trial.advance(job.get("settle", 1.5))]; T = p.t
    if case == "H":  # a push at rest at the middle
        push(trial, p, T, seed * 99.5078 + 41, job["dv"], job.get("hold", .1)); logs.append(trial.advance(3.5)); L = cat(logs); out.update(score(L, T))
    elif case == "M":  # a push during a move out and back after 1.2 s
        R = job.get("radii", [40, 60, 80])[seed % len(job.get("radii", [40, 60, 80]))]; a = math.radians(seed * GOLD); X = np.array([R * math.cos(a), R * math.sin(a)])
        trial.runner.at(T, lambda q: law.set_target(X)); trial.runner.at(T + 1.2, lambda q: law.set_target((0., 0.)))
        if job.get("dv"): push(trial, p, T + (seed * .6180339887 + .31) % 1. * 2., seed * 99.5078 + 41, job["dv"])
        logs.append(trial.advance(5.)); L = cat(logs); out.update(score(L, T, since=1.2)); z = L["t"] - T; o = (z >= 0) & (z < 1.2); d = np.hypot(*(L["pos"] - X).T); out["out10"] = float(d[o].min())
        u = X / R; out["over_out"] = round(float((L["pos"][o] @ u - R).max()), 2); out["over_back"] = round(float((-(L["pos"][z >= 1.2] @ u)).max()), 2)
        late = np.flatnonzero((z >= 1.2) & (np.hypot(*L["pos"].T) > 10)); out["back10"] = round(float(z[late[-1]] - 1.2), 3) if len(late) and late[-1] + 1 < len(z) else None
        v = np.hypot(*(L["pos"][(z > .0) & (z < .02)] - L["pos"][(z > .0) & (z < .02)][0]).T)
    elif case == "K":  # held by a hand `at` mm out, let go after `hold`
        a = math.radians(seed * GOLD); at = job.get("at", 60.); p.place_ball((at * math.cos(a), at * math.sin(a))); p.grip = True
        logs.append(trial.advance(job.get("hold", 1.))); p.grip = False; T = p.t; logs.append(trial.advance(3.5)); L = cat(logs); out.update(score(L, T))
        out["far"] = round(float(min(150., np.hypot(*L["pos"][L["t"] >= T].T).max())), 1)
    elif case == "R":  # rest error: the step test, each point 4 s
        ends, sett, marks = [], [], [disturbance(3 * seed + i) for i in range(job.get("n", 4))]
        for x in marks:
            law.set_target(x); l = trial.advance(4.); d = np.hypot(*(l["pos"] - np.asarray(x)).T); t = l["t"] - l["t"][0]; ends.append(float(np.median(d[t > 3.5]))); late = np.flatnonzero(d > 10); sett.append(float(t[late[-1]]) if len(late) and late[-1] < len(t) - 1 else None); logs.append(l)
        L = cat(logs); out.update(ends=ends, settles=sett, far=float(np.hypot(*L["pos"].T).max()), contact=bool((np.hypot(*L["pos"].T) >= RAIL).any())); z = L["t"] > 0
    elif case == "L":  # the plate's level changes by `dl` deg while the ball rests
        a = math.radians(seed * GOLD); logs.append(trial.advance(1.)); p.level = p.level + np.array([0, 0, 0, job["dl"] * math.cos(a), job["dl"] * math.sin(a), 0]); T = p.t; logs.append(trial.advance(5.)); L = cat(logs); out.update(score(L, T))
        d = np.hypot(*L["pos"].T); t = L["t"] - T; late = np.flatnonzero((t >= 0) & (d > 10)); out["back10"] = round(float(t[late[-1]]), 3) if len(late) and late[-1] < len(t) - 1 else 0. if not len(late) else None
    elif case == "W":  # a steady load of `acc` mm/s² from T on
        b = p.ball; F = b.mass * (1 + b.k) * job["acc"] * 1e-3 * np.array([math.cos(seed * 2.4), math.sin(seed * 2.4), 0.]); trial.runner.at(T, lambda q: trial.force.__setitem__(slice(None), F)); logs.append(trial.advance(5.)); L = cat(logs); out.update(score(L, T))
    elif case == "F":  # a continuous path
        from control.reference import Path as P
        path = P(job["shape"], job["R"], job["per"], job["per"]); law.set_reference(path, T); logs.append(trial.advance(3 * job["per"])); L = cat(logs); t = L["t"] - T; z = t >= job["per"]; e = L["pos"][z] - np.array([path.at(float(x))[0] for x in t[z]]); n = np.hypot(*e.T)
        out.update(rms=round(float(np.sqrt(np.mean(n**2))), 2), emax=round(float(n.max()), 1), contact=bool((np.hypot(*L["pos"].T) >= RAIL).any()))
    elif case == "J":  # chatter at rest
        logs.append(trial.advance(6.)); L = cat(logs); z = L["t"] > T; tilt = L["cmd"][z][:, 3:5]; rate = np.diff(tilt, axis=0) / np.diff(L["t"][z])[:, None]; r = np.hypot(*L["pos"][z].T)
        out.update(tilt_rms=round(float(np.sqrt(((tilt - tilt.mean(0))**2).sum(1).mean())), 3), rate_rms=round(float(np.sqrt((rate**2).sum(1).mean())), 2), end=round(float(np.median(r)), 2), rmax=round(float(r.max()), 1))
    if job.get("keep"): np.savez_compressed(job["keep"], **L, T=T)
    out["wall"] = round(time.time() - t_wall, 1); return out

if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    ap = argparse.ArgumentParser(); ap.add_argument("jobs"); ap.add_argument("-j", type=int, default=3); ap.add_argument("-o", required=True); a = ap.parse_args()
    jobs = json.loads(Path(a.jobs).read_text()); t0 = time.time()
    with ProcessPoolExecutor(a.j, mp_context=get_context("spawn")) as ex: rows = list(ex.map(run, jobs, chunksize=4))
    Path(a.o).write_text(json.dumps(rows)); print(len(rows), "runs,", round(time.time() - t0, 1), "s")
