import json, multiprocessing as mp, os
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from balance.camera import Camera
from balance.kin import CrankIK
from ident import calibrate as C, extrinsics as X, level
from ident.homing import Homing
from ident.marker import MARKS, pixels
from ident.record import job

rig = json.load(open("web/assets/rig.json"))
ik = CrankIK(rig)
SD = np.radians(level.FLOOR)


def kin(bases, bias_sd, draws=39):
    errs = []
    for seed in range(draws):
        rng = np.random.default_rng(seed)
        z = rng.normal(0, 0.02, 6)
        bias = {}
        h = Homing(ik)
        try:
            for b in bases:
                key = tuple(np.round(b, 6))
                if key not in bias:
                    bias[key] = rng.normal(0, np.radians(bias_sd), 2)
                h.add_tilt(h.level_setpoint(b, z), rng.normal(0, SD, 2) + bias[key], SD)
            zh, _ = h.solve()
        except ValueError:
            continue
        errs.append(np.degrees(z - zh))
    e = np.array(errs)
    return len(e), np.sqrt((e ** 2).mean()).round(3), np.abs(e).max().round(3)


def drv(seed):
    from ident.sim import World
    from dataclasses import replace
    z = np.random.default_rng(500 + seed).normal(0, 0.02, 6)
    w = World(zero=z, seed=seed)
    return z, [job(("hold", k, replace(w, seed=w.seed + 1000 * (k + 1)), None)) for k in range(14)]


if __name__ == "__main__":
    print("S1 kinematics (n draws, rms deg, max deg), tilt noise 0.03 deg/hold:")
    for name, bases in (("7", C.BASES), ("14 = 7x2", C.PLAN)):
        for bias in (0.0, 0.03):
            print("  ", name, "bias sd", bias, kin(bases, bias), flush=True)
    print("S4 certified:")
    from twin.space import Space
    sp = Space()
    for name, poses in (("PLAN", C.PLAN), ("CAM_POSES", C.CAM_POSES)):
        bad = []
        for i, p in enumerate(poses):
            sp.reset()
            r = sp.check(p)
            if r is not None:
                bad.append((i, str(r)[:80]))
        print("  ", name, len(poses), "not certified:", bad, flush=True)
    print("S3 camera poses (6 draws, pp fitted, pose noise 0.1mm/0.01deg):")
    cam0 = Camera(rig)
    for name, P in (("8", [C.HOME, *C.BASES]), ("12", [C.HOME, *C.BASES, *C.TESTS[1:]]), ("24", list(C.CAM_POSES))):
        out = []
        for seed in range(6):
            r = np.random.default_rng(seed)
            h = np.r_[r.normal(0, 1.7, 3), r.normal(0, .6, 3), 0.003, [3 * seed - 6, 4 - 2 * seed]]
            truth = X.moved(cam0, h)
            pn = [np.asarray(p, float) + np.r_[r.normal(0, .1, 3), r.normal(0, .01, 3)] for p in P]
            obs = [(p, pixels(q, truth) + r.normal(0, .03, (len(MARKS), 2))) for p, q in zip(P, pn)]
            d, cov, rms = X.solve(cam0, obs, sd_px=.03)
            e = X.moved(cam0, d)
            out.append([X.plate_error(truth, e, height=hh)["rms"] for hh in (0, 40, 80)])
        print("  ", name, "poses plate-plane rms mm h0/40/80 mean", np.mean(out, 0).round(3), "worst", np.max(out, 0).round(3), flush=True)
    print("S2 driver end to end (12 hidden-zero worlds):")
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4)), mp_context=mp.get_context("spawn")) as pool:
        res = list(pool.map(drv, range(12)))
    for name, n in (("5", 5), ("7", 7), ("14", 14)):
        e = []
        for z, eqs in res:
            if any(q is None for q in eqs[:n]):
                continue
            cal = C.solve(ik, eqs[:n])
            e.append(np.degrees(z - cal.zero))
        e = np.array(e)
        print("  ", name, "holds: worlds", len(e), "per-crank rms", np.sqrt((e ** 2).mean()).round(3), "max", np.abs(e).max().round(3), flush=True)
