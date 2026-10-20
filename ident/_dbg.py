import json
import numpy as np
from balance.camera import Camera
from ident import extrinsics as X, sim
from tests.test_ident_extrinsics import POSES

cam0 = Camera(json.load(open("web/assets/rig.json")))
for seed, mm, deg, df in [(0, 1, .5, .002), (1, 3, 1, .005), (2, 5, 2, -.008)]:
    rng = np.random.default_rng(seed)
    h = np.r_[rng.normal(0, mm / 3**.5, 3), rng.normal(0, deg / 3**.5, 3), df]
    obs, _, _ = sim.hold_markers(sim.World(seed=seed, cam=h), POSES)
    d, cov, rms = X.solve(cam0, obs)
    t, e = X.moved(cam0, h), X.moved(cam0, d)
    print(mm, deg, "|".join("h%d before %.2f after %.3f" % (hh, X.plate_error(t, cam0, height=hh)["rms"], X.plate_error(t, e, height=hh)["rms"]) for hh in (0, 20, 40, 80)), "sd eye mm", np.sqrt(np.diag(cov))[:3].round(3), flush=True)
