"""exp: marker pose rows (the camera sees the plate) with and without the ball's level rows."""
import json, os, sys, numpy as np
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp
from ident import calibrate as C

def job(seed):
    from balance.kin import CrankIK
    from ident import camera, sim
    from ident.homing import Homing
    ik = CrankIK(json.load(open("web/assets/rig.json")))
    z = np.random.default_rng(100 + seed).normal(0, 0.02, 6)
    w = sim.World(zero=z, seed=seed)
    sps = [C.BASES[i] for i in (0, 1, 2, 3, 4)] + [C.TESTS[3]]
    holds, local, cam = sim.hold_markers(w, sps, hold=1.5, move=1.0)
    rng = np.random.default_rng(seed)
    out = {}
    def left(h, zh):
        e = np.array([h.stands(sp, z - zh) - sp for sp in C.TESTS])
        return float(np.abs(e[:, :3]).max()), float(np.abs(e[:, 3:]).max())
    for name, with_marks, with_tilt in (("tilt7", False, True), ("marks6", True, False), ("both", True, True)):
        h = Homing(ik)
        if with_tilt:
            for b in C.BASES:
                h.add_tilt(h.level_setpoint(b, z), rng.normal(0, np.radians(0.03), 2), np.radians(0.03))
        if with_marks:
            nfr = 70
            camera.pose_rows(h, holds, cam, local, 0.3, nfr)
        zh, cov = h.solve()
        out[name] = left(h, zh)
    # the pose the markers reported vs where the plate truly stood is bounded by the camera model: print the first
    from ident.marker import pose_from_pixels
    p, c = pose_from_pixels(holds[0][1], cam, local, sps[0], 0.3 / np.sqrt(70))
    h = Homing(ik)
    out["pose0_err"] = (p - h.stands(sps[0], z)).tolist()
    out["pose0_sd"] = np.sqrt(np.diag(c)).tolist()
    return seed, out

if __name__ == "__main__":
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 1)), mp_context=mp.get_context("spawn")) as ex:
        for s, o in ex.map(job, range(int(sys.argv[1]))):
            print(s, {k: (np.round(v, 3).tolist() if not isinstance(v, tuple) else tuple(round(x, 3) for x in v)) for k, v in o.items()}, flush=True)
