"""Hashes of whole simulated runs, to compare two trees bit for bit: G and H as shipped, F with nothing learnt (roll_max 0 where the filter has it)."""
import dataclasses, hashlib, inspect, json, sys
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from control.balancer import Balancer, ControlSpec
from control.balltests import program
from control.estimator import BallKF, KFSpec
from evals.balltests import draw, verdict
from evals.scenarios import run
from host.base.balljudge import said
from host.session import modes
from host.session.simtrial import lag
from hw.ballsample import resolve
from plant.ballbody import pivot
has = lambda c, d: {k: v for k, v in d.items() if k in {f.name for f in dataclasses.fields(c)}}
off, free = has(KFSpec, {"roll_max": 0.0, "answer_max": 0.0}), has(ControlSpec, {"join": 1e9})
class Free(Balancer):
    """Its feedback not kept to the plate's tilt rate, where the tree does that."""
    if "rate" in inspect.signature(Balancer._want).parameters:
        def _want(self, t, est, rate): return super()._want(t, est, 1e15)
def one(job):
    test, truth = job
    modes.BallKF = lambda k, spec: BallKF(k, dataclasses.replace(spec, **off) if test[0] == "F" else spec)  # (G and H: as shipped)
    level, camera = draw(0); p = program(test, 0)
    _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=0, truth=resolve(truth), policy=lambda n, plant, c, cone: (Free if test[0] == "F" else Balancer)(n.k, pivot(plant), cone, dataclasses.replace(c, **free) if test[0] == "F" else c, lag=lag("tennis")))
    h = hashlib.sha256()
    for k in ("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "crank_q"): h.update(np.ascontiguousarray(log[k]).tobytes())
    return f"{test} {truth} {len(log['t'])} {h.hexdigest()} {said(verdict(p, log))}"
if __name__ == "__main__":
    with ProcessPoolExecutor(4) as ex:
        for r in ex.map(one, [(t, b) for t in ("F4", "F6", "G3", "G5", "H3", "H6") for b in ("tennis", "rand:3")]): print(r, flush=True)
