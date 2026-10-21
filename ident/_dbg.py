import copy, json
import numpy as np
from balance.camera import Camera
from ident import extrinsics as X
from ident.marker import MARKS, pixels
from tests.test_ident_extrinsics import POSES

cam0 = Camera(json.load(open("web/assets/rig.json")))
print("w,h,f", cam0.w, cam0.h, cam0.f)
rng = np.random.default_rng(0)
for dx, dy in [(0, 0), (3, 0), (5, 5), (10, 0), (10, 10)]:
    out = []
    for seed in range(4):
        r = np.random.default_rng(seed)
        h = np.r_[r.normal(0, 1.7, 3), r.normal(0, .6, 3), 0.003]
        truth = X.moved(cam0, h)
        truth.w = truth.w + 2 * dx
        truth.h = truth.h + 2 * dy
        poses = [np.asarray(p, float) + np.r_[r.normal(0, .1, 3), r.normal(0, .01, 3)] for p in POSES]
        obs = [(p, pixels(q, truth) + r.normal(0, .03, (len(MARKS), 2))) for p, q in zip(POSES, poses)]
        d, _, rms = X.solve(cam0, obs, sd_px=.03)
        print('   pp fit', d[7:9].round(2), 'true', (dx, dy), 'eye err', np.abs(d[:3]-h[:3]).round(2), flush=True)
        e = X.moved(cam0, d)
        out.append([X.plate_error(truth, e, height=hh)["rms"] for hh in (0, 40, 80)] + [rms])
    print("principal point off (%d,%d) px:" % (dx, dy), "plate-plane rms mm at h 0/40/80 + px rms, worst of 4:", np.max(out, 0).round(3), flush=True)
