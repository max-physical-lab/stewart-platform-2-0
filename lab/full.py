"""lab/full.py TEST SEED TRUTH OUT.npz: one run of the full simulator, its rows (t from the program's start, true x y vx vy, cmd rx ry, pose rx ry) kept"""
import sys
from dataclasses import replace
import numpy as np
from control import balltests
from control.balancer import ControlSpec
from evals.balltests import draw, verdict
from evals.scenarios import run
from hw.ballsample import resolve
test, seed, truth, out = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
level, camera = draw(seed, 0)
p = balltests.program(test, seed)
_, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, control=ControlSpec(), seed=seed, truth=resolve(truth))
v = verdict(p, log)
print(test, seed, "ok" if v["ok"] else "--", v["void"], v["fail"])
t0 = log["began"] or 0.0
f = np.array([(q.t - log["t0"] - t0, *q.xy) for q in log["frames"] if q.xy is not None])
np.savez_compressed(out, t=(log["t"] - t0).astype(np.float32), pos=np.asarray(log["pos"], np.float32), vel=np.asarray(log["vel"], np.float32), cmd=np.asarray(log["cmd"], np.float32), pose=np.asarray(log["pose"], np.float32), frames=f.astype(np.float32), level=level)
