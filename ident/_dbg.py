import json, multiprocessing as mp, os
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from balance.kin import CrankIK
from ident import calibrate as C
from ident.homing import Homing
from ident.record import job

rig = json.load(open("web/assets/rig.json"))
ik = CrankIK(rig)


def drv(seed):
    from dataclasses import replace
    from ident.sim import World
    z = np.random.default_rng(500 + seed).normal(0, 0.02, 6)
    w = World(zero=z, seed=seed)
    return z, [job(("hold", k, replace(w, seed=w.seed + 1000 * (k + 1)), None)) for k in range(14)]


if __name__ == "__main__":
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4)), mp_context=mp.get_context("spawn")) as pool:
        res = list(pool.map(drv, range(16)))
    h = Homing(ik)
    raw = np.array([[np.abs(h.stands(sp, z) - sp)[:3].max(), np.abs(h.stands(sp, z) - sp)[3:].max()] for z, _ in res for sp in C.TESTS])
    print("raw (no calibration): max over worlds x tests mm/deg", raw.max(0).round(2), "rms-ish mean", raw.mean(0).round(2))
    for n in (5, 7, 14):
        e, pe = [], []
        for z, eqs in res:
            if any(q is None for q in eqs[:n]):
                continue
            cal = C.solve(ik, eqs[:n])
            e.append(np.degrees(z - cal.zero))
            d = np.array([h.stands(sp, z - cal.zero) - sp for sp in C.TESTS])
            pe.append([np.abs(d[:, :3]).max(), np.abs(d[:, 3:]).max(), np.sqrt((d[:, :3] ** 2).mean()), np.sqrt((d[:, 3:] ** 2).mean())])
        e, pe = np.array(e), np.array(pe)
        print(n, "holds, worlds", len(e), "crank rms %.3f max %.3f deg | plate over the 5 test poses: max pos %.3f mm (median of worlds %.3f) max rpy %.3f deg (median %.3f) | rms pos %.3f mm rms rpy %.3f deg" % (
            np.sqrt((e ** 2).mean()), np.abs(e).max(), pe[:, 0].max(), np.median(pe[:, 0]), pe[:, 1].max(), np.median(pe[:, 1]), np.sqrt((pe[:, 2] ** 2).mean()), np.sqrt((pe[:, 3] ** 2).mean())), flush=True)
        if n == 14:
            print("  Cal.cov check (calibrate.check) 1 sigma:", C.check(ik, cal), flush=True)
