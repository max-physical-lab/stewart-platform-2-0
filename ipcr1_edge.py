"""How far the crank zeros must change, with the drives on, before their FK closes on no pose and the daemon drops the trim (not for main)."""
import itertools

import numpy as np

from core.rig import rig_of
from host.base.rigdata import PARK_POSE
from kin.crank import CrankIK

ik = CrankIK(rig_of())
rng = np.random.default_rng(1)
dirs = [np.eye(6)[i] * s for i in range(6) for s in (1, -1)]
dirs += [np.array(s, float) for s in itertools.product((1, -1), repeat=6)]
poses = {
    "park": [np.array(PARK_POSE, float)],
    "home": [np.zeros(6)],
    "within 10 deg, 15 mm, z -10..30": [
        np.r_[rng.uniform(-15, 15, 2), rng.uniform(-10, 30), rng.uniform(-10, 10, 3)] for _ in range(150)
    ],
    "z 100..135, 5 deg": [np.r_[rng.uniform(-5, 5, 2), rng.uniform(100, 135), rng.uniform(-5, 5, 3)] for _ in range(80)],
}
for name, ps in poses.items():
    least, where, n, runs = 99.0, None, 0, 0
    for p in ps:
        try:
            q = ik.solve(p, None)
        except (ValueError, TypeError):
            q, ok = ik.reach(p)
            if not ok.all():
                continue
        runs += 1
        for d in dirs:
            for a in np.arange(0.5, 11.6, 0.5):
                try:
                    ik.forward(q + np.radians(a) * d, p)
                except ValueError:
                    n += 1
                    if a < least:
                        least, where = a, (np.round(p, 1).tolist(), d.tolist(), np.round(np.degrees(q), 1).tolist())
                    break
    print(f"EDGE {name}: {runs} poses, {n} of {runs * len(dirs)} directions lose the pose below 11.5 deg, the first at {least} deg: {where}", flush=True)
