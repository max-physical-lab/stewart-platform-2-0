"""The levels on the simulated machine, the resistance learnt, told or not at all: python sim.py JOBS.json [WORKERS] > out.jsonl
JOBS: {"tests":[..],"seeds":[..],"truths":["tennis","rand"],"late":[0,0.015],"variants":{"today":{"roll_max":0},"learnt":{},"x2":{"times":2}}}"""
import sys, os, json, dataclasses, math, importlib
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D)
from collections import deque
from bisect import bisect_left
from control.ballfit import UNKNOWN
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from control import balancer, reference
from control.balancer import Balancer, ControlSpec
from control.estimator import BallKF, KFSpec
from control.balltests import program
from evals.balltests import draw, verdict, describe
from evals.scenarios import run
from host.base.balljudge import said
from stretch import given
from wlaw import want
from host.safety.accel import guard_readings
from host.session import modes, simtrial
from host.session.simtrial import lag
from hw.ballsample import resolve
from plant.ballbody import pivot

BASE = {}
POST = simtrial.Trial.__post_init__
MODS = sorted({k for v in json.load(open(sys.argv[1]))['variants'].values() for k in v.get('mod', {})}) if len(sys.argv) > 1 else []
for k in MODS: m, a = k.rsplit('.', 1); BASE[k] = getattr(importlib.import_module(m), a)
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
    if truth.startswith("tennis"): truth += ("," if ":" in truth else ":") + f"relief_seed={seed + 40}"
    ball = resolve(truth); rho = 9806.65 / (1 + ball.k) * ball.roll / ball.radius; opt = dict(opt); times = opt.pop("times", None); give = opt.pop("give", None); ctl = opt.pop("ctl", {}); w = opt.pop("w", None); main = opt.pop("main", False); back = opt.pop("back", "all")
    for k, x in {**BASE, **opt.pop("mod", {})}.items(): m, a = k.rsplit(".", 1); setattr(importlib.import_module(m), a, x)
    balancer.eased = (lambda path, rate: path) if main else reference.eased  # (main: the law of origin/main)
    if main: opt = {**opt, "roll_max": 0.0, "answer_max": 0.0}; ctl = {**ctl, "join": 1e9}
    gain = 1.55 / (1 + ball.k) - 1; dgain = opt.pop("dgain", 0.0)
    first = []
    class Told(BallKF):
        def __init__(self, k, spec):
            super().__init__(k, spec)
            if times is not None: self.fit.now = UNKNOWN._replace(roll=times * rho, answer=1 + gain + dgain)
        def _learn(self, dt):
            if times is None:
                super()._learn(dt)
            first.append((self.t, self.fit.now)); 
        def restart(self): now = self.fit.now; super().restart(); self.fit.now = now if times is not None else self.fit.now
    class Law(Balancer):
        def set_path(self, path, t0): self.began = t0; laws.append(self); super().set_path(path if give is None else given(path, give * self.w_cap), t0)
        def _want(self, t, est, rate):
            K = self.K
            if back == "ff" and est.get("led"): self.K = K * np.array([est["led"][2]] * 2 + [1.0, 1.0])
            try: return super()._want(t, est, 1e15 if main else rate) if w is None else want(*w)(self, t, est, rate)
            finally: self.K = K
    laws = []
    modes.BallKF = lambda k, spec: Told(k, dataclasses.replace(spec, **opt))
    row = {"test": test, "variant": name, "truth": truth, "late": late, "seed": seed}
    try:
        _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=seed, truth=ball,
                     policy=lambda n, plant, c, cone: Law(n.k, pivot(plant), cone, dataclasses.replace(c, **ctl), lag=lag("tennis")))
    except Exception as e: return {**row, "error": f"{type(e).__name__}: {e}"[:300]}
    if log["began"] is None: return {**row, "error": "the ball never came to rest at the centre: the path did not begin"}
    v = verdict(p, log); on = (log["crank_t"] >= log["began"]) & (log["crank_t"] <= log["began"] + p.secs)
    speed, push = guard_readings(log["crank_t"][on], log["crank_q"][on]); est = keep[0].mode.est
    at = laws[-1].began if laws else log["began"]; ts = [f[0] for f in first]
    say = lambda f: [round(f.roll), round(f.roll_sd), round(f.answer - 1, 2), round(f.answer_sd, 2), round(float(np.hypot(*f.level)))]
    learnt = [say(first[min(bisect_left(ts, at + d), len(ts) - 1)][1]) for d in (0, 1.5, 2.5, 4, 20)]
    return {**row, "ok": v["ok"], "void": v["void"], "path": v.get("path"), "steps": v.get("steps"), "fail": v.get("fail"), "end": v.get("end"), "said": said(v), "crank": [round(float(speed.max()), 1), round(float(push.max()))],
            "th": learnt, "rho": round(rho), "gain": round(1.55 / (1 + ball.k) - 1, 3)}

if __name__ == "__main__":
    J = json.load(open(sys.argv[1]))
    jobs = [(t, n, o, b, l, s) for t in J["tests"] for l in J.get("late", [0.0]) for b in J["truths"] for n, o in J["variants"].items() for s in J["seeds"]]
    with ProcessPoolExecutor(int(sys.argv[2]) if len(sys.argv) > 2 else 4) as ex:
        for r in ex.map(one, jobs): print(json.dumps(r), flush=True)
