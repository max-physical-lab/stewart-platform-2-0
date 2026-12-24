"""The levels on the simulated machine, the resistance learnt, told or not at all: python sim.py JOBS.json [WORKERS] > out.jsonl
JOBS: {"tests":[..],"seeds":[..],"truths":["tennis","rand"],"late":[0,0.015],"variants":{"today":{"roll_max":0},"learnt":{},"x2":{"times":2}}}"""
import sys, os, json, dataclasses, math
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D)
from collections import deque
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from control.balancer import Balancer, ControlSpec
from control.estimator import BallKF, KFSpec
from control.balltests import program
from evals.balltests import draw, verdict, describe
from evals.scenarios import run
from host.base.balljudge import said
from stretch import given
from host.safety.accel import guard_readings
from host.session import modes, simtrial
from host.session.simtrial import lag
from hw.ballsample import resolve
from plant.ballbody import pivot

POST = simtrial.Trial.__post_init__
def one(job):
    test, name, opt, truth, late, seed = job
    keep = []
    def post(self):
        POST(self); keep.append(self)
        if late > 0:
            m = self.machine; send = m.send; q = deque([None] * round(late * self.rate))
            def slow(x, t): q.append(np.array(x)); y = q.popleft(); return send(x if y is None else y, t)
            m.send = slow
    simtrial.Trial.__post_init__ = post
    level, camera = draw(seed); p = program(test, seed)
    if truth == "rand": truth = f"rand:{seed}"
    ball = resolve(truth); rho = 9806.65 / (1 + ball.k) * ball.roll / ball.radius; opt = dict(opt); times = opt.pop("times", None); give = opt.pop("give", None)
    gain = 1.55 / (1 + ball.k) - 1; dgain = opt.pop("dgain", 0.0)
    class Told(BallKF):
        def _forget_roll(self): super()._forget_roll(); self.learnt = times * rho, gain + dgain
        def _learn(self, x, a, dt): pass
    class Law(Balancer):
        def set_path(self, path, t0): super().set_path(path if give is None else given(path, give * self.w_cap), t0)
    modes.BallKF = lambda k, spec: (BallKF if times is None else Told)(k, dataclasses.replace(spec, **opt))
    row = {"test": test, "variant": name, "truth": truth, "late": late, "seed": seed}
    try:
        _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=seed, truth=ball,
                     policy=lambda n, plant, c, cone: Law(n.k, pivot(plant), cone, c, lag=lag("tennis")))
    except Exception as e: return {**row, "error": f"{type(e).__name__}: {e}"[:300]}
    if log["began"] is None: return {**row, "error": "the ball never came to rest at the centre: the path did not begin"}
    v = verdict(p, log); on = (log["crank_t"] >= log["began"]) & (log["crank_t"] <= log["began"] + p.secs)
    speed, push = guard_readings(log["crank_t"][on], log["crank_q"][on]); est = keep[0].mode.est
    return {**row, "ok": v["ok"], "void": v["void"], "path": v.get("path"), "steps": v.get("steps"), "fail": v.get("fail"), "end": v.get("end"), "said": said(v), "crank": [round(float(speed.max()), 1), round(float(push.max()))],
            "th": [round(est.learnt[0]), round(est.learnt[1], 2)], "rho": round(rho), "gain": round(1.55 / (1 + ball.k) - 1, 3)}

if __name__ == "__main__":
    J = json.load(open(sys.argv[1]))
    jobs = [(t, n, o, b, l, s) for t in J["tests"] for l in J.get("late", [0.0]) for b in J["truths"] for n, o in J["variants"].items() for s in J["seeds"]]
    with ProcessPoolExecutor(int(sys.argv[2]) if len(sys.argv) > 2 else 4) as ex:
        for r in ex.map(one, jobs): print(json.dumps(r), flush=True)
