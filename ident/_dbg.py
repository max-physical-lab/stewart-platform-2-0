import json
import numpy as np
from balance.kin import CrankIK
from ident import calibrate as C
from ident import level
from ident.homing import Homing

ik = CrankIK(json.load(open("web/assets/rig.json")))
SD = np.radians(level.FLOOR)
for name, bases in (("14 = 7 twice", list(C.BASES) * 2), ("21 = 7 thrice", list(C.BASES) * 3)):
    err, pe, cs = [], [], []
    for seed in range(40):
        rng = np.random.default_rng(seed)
        z = rng.normal(0, 0.02, 6)
        h = Homing(ik)
        try:
            for b in bases:
                h.add_tilt(h.level_setpoint(b, z), rng.normal(0, SD, 2), SD)
            zh, cov = h.solve()
        except ValueError:
            print("skip seed", seed, flush=True)
            continue
        err.append(np.degrees(z - zh))
        cs.append(np.degrees(np.sqrt(np.diag(cov))))
        e = np.array([h.stands(sp, z - zh) - sp for sp in C.TESTS])
        pe.append([np.abs(e[:, :3]).max(), np.abs(e[:, 3:]).max()])
    err = np.array(err)
    print(name, "per-crank err deg: rms", np.sqrt((err**2).mean()).round(3), "per leg rms", np.sqrt((err**2).mean(0)).round(3), "max", np.abs(err).max().round(3),
          "| Cal.cov sd mean", np.mean(cs).round(3), "| plate max over TESTS mm/deg: median", np.median(pe, 0).round(3), "max", np.max(pe, 0).round(3), flush=True)
