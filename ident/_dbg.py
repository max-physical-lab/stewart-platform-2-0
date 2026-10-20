import json
import numpy as np
from balance.camera import Camera
from balance.extcam import preset
from ident import extrinsics as X, sim
from ident.calibrate import BASES, HOME
from tests.test_ident_extrinsics import POSES

cam0 = Camera(json.load(open("web/assets/rig.json")))
for seed, mm, deg, df in [(0, 1, .5, .002), (1, 3, 1, .005), (2, 5, 2, -.008), (3, 5, 2, .01)]:
    rng = np.random.default_rng(seed)
    h = np.r_[rng.normal(0, mm / 3**.5, 3), rng.normal(0, deg / 3**.5, 3), df]
    obs, _, _ = sim.hold_markers(sim.World(seed=seed, cam=h), POSES)
    d, cov, rms = X.solve(cam0, obs)
    t = X.moved(cam0, h)
    print("plate cam", mm, deg, df, "before", {k: round(v, 2) for k, v in X.plate_error(t, cam0).items()}, "after", {k: round(v, 3) for k, v in X.plate_error(t, X.moved(cam0, d)).items()}, "px rms", round(rms, 3), flush=True)
    print("   at ball height 40mm: before", round(X.plate_error(t, cam0, height=40)["rms"], 2), "after", round(X.plate_error(t, X.moved(cam0, d), height=40)["rms"], 3), flush=True)
jig = np.array([[x, y, z] for x in (-60., 60.) for y in (-60., 60.) for z in (150., 250., 350.)])
vol = np.array([[x, y, z] for x in (-100., 0., 100.) for y in (-100., 0., 100.) for z in (200., 400.)])
rng = np.random.default_rng(0)
for mm, deg in [(1, .5), (3, 1), (5, 2)]:
    out = []
    for cam in preset("ext3").cams:
        h = np.r_[rng.normal(0, mm / 3**.5, 3), rng.normal(0, deg / 3**.5, 3)]
        t = X.moved_ext(cam, h)
        ok = t.in_view(jig, 20.0)
        px = t.project(jig[ok])[0] + rng.normal(0, .1, (ok.sum(), 2))
        d, _, rms = X.solve_ext(cam, jig[ok] + rng.normal(0, .2, (ok.sum(), 3)), px, sd_px=.1)
        out.append((int(ok.sum()), round(X.ray_error(t, cam, vol)["rms"], 2), round(X.ray_error(t, X.moved_ext(cam, d), vol)["rms"], 3), round(rms, 2)))
    print("rim", mm, deg, "(visible, before mm, after mm, px)", out, flush=True)
