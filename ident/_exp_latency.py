import json, sys, numpy as np
from balance.kin import CrankIK
from balance.sensor import CameraSpec
from ident import latency, sim
rig = json.load(open("web/assets/rig.json")); ik = CrankIK(rig)
for lat in (0.012, 0.031, 0.058):
    w = sim.World(zero=np.random.default_rng(5).normal(0, 0.02, 6), camera=CameraSpec(latency=lat), seed=3)
    run, local, cam = sim.shake(w, 5.0)
    r = latency.estimate(run, ik, cam, local)
    print("true %.4f -> est %.4f (sd %.5f) err %.2f ms rms_px %.2f frames %d" % (lat, r["tau"], r["sd"], 1e3 * (r["tau"] - lat), r["rms_px"], r["frames"]), flush=True)
