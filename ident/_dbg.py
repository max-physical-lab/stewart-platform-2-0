import json
import numpy as np
from balance.camera import Camera
from ident import extrinsics as X
from ident.calibrate import HOME, TESTS
from ident.marker import MARKS, pixels
from tests.test_ident_extrinsics import POSES

cam0 = Camera(json.load(open("web/assets/rig.json")))
g = np.random.default_rng(7)
EXTRA = [HOME + np.r_[g.uniform(-30, 30, 2), g.uniform(-25, 40), g.uniform(-8, 8, 2), g.uniform(-20, 20)] for _ in range(12)]
SETS = {"8 poses": POSES, "8+5 tests": POSES + list(TESTS), "8+5+12 spread": POSES + list(TESTS) + EXTRA}
for name, poses_ in SETS.items():
    for pp in (False, True):
        out = []
        for seed in range(6):
            r = np.random.default_rng(seed)
            h = np.r_[r.normal(0, 1.7, 3), r.normal(0, .6, 3), 0.003]
            truth = X.moved(cam0, h)
            poses = [np.asarray(p, float) + np.r_[r.normal(0, .1, 3), r.normal(0, .01, 3)] for p in poses_]
            obs = [(p, pixels(q, truth) + r.normal(0, .03, (len(MARKS), 2))) for p, q in zip(poses_, poses)]
            d, _, rms = X.solve(cam0, obs, sd_px=.03, principal_point=pp)
            e = X.moved(cam0, d)
            out.append([X.plate_error(truth, e, height=hh)["rms"] for hh in (0, 40, 80)] + [np.degrees(np.abs(d[3:6] - h[3:6])).max() * 0 + np.abs(d[3:6] - h[3:6]).max()])
        print(name, "pp" if pp else "no pp", "plate-plane rms mm h0/40/80 (mean, worst of 6) + max rot err deg:", np.mean(out, 0).round(3), np.max(out, 0).round(3), flush=True)
