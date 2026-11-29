"""Stamp A MuJoCo check (diagnostic): the probe's proxy gap (balance/through.py held) for the three clamp_b x clamp_b rows at the
j26 pose (t 0.370 s, 60 N drag), on the assets' own model, and the closest pair of proxy pieces MuJoCo reports.
Usage: uv run python -I tools/stampa_mj.py"""

import json
import sys
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS, MM  # noqa: E402
from balance.through import FAR_MM, collidable, held, samples  # noqa: E402
from twin.proxies import covering, pieces  # noqa: E402

ROWS = [("legs/leg_4/crank_yoke/clamp_b", "legs/leg_5/crank_yoke/clamp_b", (50.0, 86.6), (-0.87, 0.5)),
        ("legs/leg_0/crank_yoke/clamp_b", "legs/leg_1/crank_yoke/clamp_b", (-100.0, 0.0), (0.0, -1.0)),
        ("legs/leg_2/crank_yoke/clamp_b", "legs/leg_3/crank_yoke/clamp_b", (50.0, -86.6), (0.87, 0.5))]
T = 0.37


def main() -> None:
    xml = ASSETS / "stewart.xml"
    rig = json.loads((ASSETS / "rig.json").read_text())
    for a, b, point, u in ROWS:
        plant, f = drag(xml, point, DRAG_N * np.r_[u, 0.0], T + 0.05, T + 0.05)
        m = plant.m
        smp = samples(m, rig, f)
        k = int(np.argmin(np.abs(np.asarray(f.t) - T)))
        qpos = np.asarray(f.qpos[k])
        pa, pb = covering(a), covering(b)
        assert pa is not None and pb is not None
        d = mujoco.MjData(m)
        gap = held(m, d, qpos, pa, pb)
        d.qpos[:] = qpos
        mujoco.mj_kinematics(m, d)
        names = [m.geom(i).name for i in range(m.ngeom)]
        best = (np.inf, "", "")
        for ga in pieces(pa, names):
            for gb in pieces(pb, names):
                if collidable(m, m.geom(ga).id, m.geom(gb).id):
                    g = mujoco.mj_geomDistance(m, d, m.geom(ga).id, m.geom(gb).id, FAR_MM * MM, np.zeros(6)) / MM
                    if g < best[0]:
                        best = (g, ga, gb)
        print(f"{a} x {b} | proxies {pa} x {pb} | held gap {gap} | closest pair {best[1]} x {best[2]} at {best[0]:.3f} mm | "
              f"pieces {len(pieces(pa, names))} / {len(pieces(pb, names))} | pose {np.round(smp[k]['pose'], 2).tolist()}",
              flush=True)


if __name__ == "__main__":
    main()
