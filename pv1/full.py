"""The whole simulated machine (MuJoCo, firmware, camera): a path, a blow that throws the ball at the rail or off its way, learning against not learning; and the path left at speed (the page goes)."""
import dataclasses
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from control.balancer import Balancer
from control.balltests import program
from control.estimator import BallKF, KFSpec
from evals import scenarios
from evals.balltests import draw
from evals.scenarios import run
from host.safety.accel import guard_readings
from host.session import modes
from host.session.simtrial import lag
from hw.ballsample import resolve
from plant.ballbody import pivot

ORIG = scenarios._Played.start


def one(job):
    test, seed, truth, what, at, size, name = job
    keep = []

    class KF(BallKF):
        def predict(s, t, a, rolls=False):
            super().predict(t, a, rolls)
            keep.append((t, s.roll, s.told))

    modes.BallKF = lambda k, spec: KF(k, dataclasses.replace(spec, roll_max=0.0) if name == "off" else spec)

    def start(self, t):
        ORIG(self, t)
        if what == "kick":
            b = math.radians(seed * 97 % 360)
            self.trial.runner.at(t + at, lambda q: q.kick(size * np.array([math.cos(b), math.sin(b)])))
        elif what == "end":
            self.due = t + at

    scenarios._Played.start = start
    level, camera = draw(seed)
    p = program(test, seed)
    ball = resolve(f"rand:{seed}" if truth == "rand" else truth)
    try:
        _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=seed, truth=ball, policy=lambda n, pl, c, cone: Balancer(n.k, pivot(pl), cone, c, lag=lag("tennis")))
    except Exception as e:
        return job, f"{type(e).__name__}: {e}"[:300]
    if log["began"] is None:
        return job, "never began"
    t0, t, xy = log["began"], log["t"], log["pos"]
    off, r = np.hypot(*(xy - p.path.at(t - t0)[0]).T), np.hypot(*xy.T)
    k = np.array(keep)
    k[:, 0] -= log["t0"] + t0
    s, a = guard_readings(log["crank_t"], log["crank_q"])
    w = (t >= t0 + at) & (t < t0 + at + 6)
    late = (t >= t0 + at + 1.5) & (t < t0 + at + 6)
    before = (t >= t0 + 3) & (t < t0 + at)
    tilt = np.hypot(log["cmd"][:, 3], log["cmd"][:, 4])
    roll = lambda x: float(np.interp(at + x, k[:, 0], k[:, 1]))
    q = lambda x: round(float(x), 1)
    return job, dict(rho=q(9806.65 / (1 + ball.k) * ball.roll / ball.radius), k=round(ball.k, 2), rms_before=q(np.sqrt(np.mean(off[before] ** 2))), max_after=q(off[w].max()), rms_after=q(np.sqrt(np.mean(off[late] ** 2))), far=q(r[w].max()), rail_s=round(float((r[w] > 120).mean() * 6), 2),
                     tilt=q(tilt[w].max()), crank=round(float(a.max())), roll=[round(roll(x)) for x in (-0.1, 0.5, 1, 2, 4, 6)], off_plate=bool(np.hypot(*xy[-1]) > 140), end_r=q(r[-1]))


if __name__ == "__main__":
    jobs = [tuple(j) + (n,) for j in json.loads(sys.argv[1]) for n in ("off", "on")]
    with ProcessPoolExecutor(4) as ex:
        for j, r in ex.map(one, jobs):
            print(*j, json.dumps(r) if isinstance(r, dict) else r, flush=True)
