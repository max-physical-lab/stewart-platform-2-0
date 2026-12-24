"""pb.py's cases on the repo's full simulator (host/session/simtrial.py Trial, the G474 firmware over MuJoCo). Same jobs, same scores."""
import argparse, json, math, sys, time
from dataclasses import replace
from pathlib import Path
import numpy as np
import pb, filters
from late_plate import Late
import host.session.modes as modes
from control.balancer import Balancer, ControlSpec
from control.estimator import BallKF, KFSpec
from evals.perturb import tilt_cap
from evals.randomballs import draw
from host.machine.balllag import ball_lag
from host.session.simtrial import Trial, WARMUP
from hw.ball import BALLS
from hw.ballsample import resolve
from hw.camera import CameraSpec
from plant.plant import Plant

class Runs:
    """pb.run's trial: `advance`, `runner.at`, `force` over the full plant"""
    def __init__(s, trial, plant):
        s.t, s.p, s.runner, s.force, s.hold = trial, plant, trial.runner, np.zeros(3), None; m = plant.ball.mass * (1 + plant.ball.k)
        def act(p):
            p.push[:] = s.force
            if s.p.grip:
                b = p.ball_state(); s.hold = b["pos"][:2].copy() if s.hold is None else s.hold; f = -(150.**2) * (b["pos"][:2] - s.hold) - 300. * b["vel"][:2]; R, _ = p.plate_frame(); p.push[:] = m * 1e-3 * (R @ np.array([*f, 0.]))
        trial.runner.on_tick.append(act)
    def advance(s, dur, every=.005):
        p, est = s.p, s.t.mode; dt = p.m.opt.timestep; step = round(every / dt); end = p.s + round(dur / dt); rows = []; nan2 = np.full(2, np.nan)
        while p.s < end:
            stop = min((p.s // step + 1) * step, end); s.runner.advance((stop - .5) * dt); b, e = p.ball_state(), est.est.state()
            rows.append((p.t, b["pos"][:2], b["vel"][:2], e.get("pos", nan2), e.get("vel", nan2), e.get("bias", nan2), s.t.host.setpoint.copy(), p.pose(), b["pos"][2]))
        return {c: np.array([r[i] for r in rows]) for i, c in enumerate(("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "gap"))}

def setup(job):
    ball = job.get("ball", "tennis"); nominal = BALLS[ball]; seed = job["seed"]; level, cam = draw(seed) if job.get("draw", True) else ([0., 0.], CameraSpec())
    if job.get("cam"): cam = CameraSpec(**job["cam"])
    if "level" in job: level = job["level"]
    truth = resolve(job["truth"].format(seed=seed)) if job.get("truth") else nominal; p = Plant(truth); p.grip = False; tau = ball_lag(ball)
    c = np.array([0., 0., p.plate_top + (1 + nominal.k) * nominal.radius_mm]); law = filters.Law(nominal.k, c, job.get("cone", 19.511), replace(ControlSpec(), **job.get("ctl", {})), lag=tau); KF = BallKF
    law.ff = job.get("ff", 0.)
    if job.get("var"): KF = filters.make(job["var"], law)
    modes.BallKF = KF; pol = Late(law, job["late"]) if job.get("late") else law
    if job.get("late"): pol.bound = law.bound
    t = Trial(p, pol, camera=cam, kf=replace(KFSpec(), **job.get("kf", {})), lag=tau, seed=seed, level=tuple(level), base=tuple(p.home), host_ball=nominal)
    r = Runs(t, p); r.advance(t.t_base - p.t + WARMUP); return r, law, p, truth

def run(job):
    pb.setup = setup
    try: return pb.run(job)
    except Exception as e: return dict(job, error=f"{type(e).__name__}: {e}")

if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    ap = argparse.ArgumentParser(); ap.add_argument("jobs"); ap.add_argument("-j", type=int, default=3); ap.add_argument("-o", required=True); a = ap.parse_args()
    jobs = json.loads(Path(a.jobs).read_text()); t0 = time.time()
    with ProcessPoolExecutor(a.j, mp_context=get_context("spawn")) as ex: rows = list(ex.map(run, jobs, chunksize=1))
    bad = [r for r in rows if "error" in r]; Path(a.o).write_text(json.dumps([r for r in rows if "error" not in r])); print(len(rows), "runs,", len(bad), "errors,", round(time.time() - t0, 1), "s"); [print(b) for b in bad[:3]]
