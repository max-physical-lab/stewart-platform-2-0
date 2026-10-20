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
    print("eye err mm", np.abs(d[:3] - h[:3]).round(3), "rot err deg", np.abs(d[3:6] - h[3:6]).round(4), "f err", round(d[6] - h[6], 5), "ray angle err deg", np.degrees(np.linalg.norm(0)) , flush=True)
