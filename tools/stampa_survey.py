"""Stamp A survey placement (untracked): for each j21 row's drag, at t = 0.33 and 0.53 s, (i) the pair's signed mesh distance
from the survey's own placement (space/trajectory.py Walker.joints: MuJoCo's plate pose and MuJoCo's joint angles, the same
state balance/contacts.py judged), and (iii) the IK crank solution of MuJoCo's plate pose against MuJoCo's own cranks.
Usage: uv run python -I tools/stampa_survey.py"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS  # noqa: E402
from balance.through import samples  # noqa: E402
from space.trajectory import Walker  # noqa: E402

ROWS = {"a leg3/leg4": ("legs/leg_3/rod_yoke/clamp_b", "legs/leg_4/crank_yoke/clamp_a", np.array([-50.0, -86.6]),
                        np.array([0.87, -0.5])),
        "b leg5 clamp/plate": ("legs/leg_5/crank_yoke/clamp_b", "platform/moving_plate", np.array([50.0, -86.6]),
                               np.array([0.5, -0.87]))}
TIMES = (0.33, 0.53)


def main() -> None:
    xml = ASSETS / "stewart.xml"
    rig = json.loads((ASSETS / "rig.json").read_text())
    walker = Walker()
    if True:
        for name, (a, b, point, u) in ROWS.items():
            plant, f = drag(xml, point, DRAG_N * np.r_[u, 0.0], max(TIMES) + 0.05, max(TIMES) + 0.05)
            smp = samples(plant.m, rig, f)
            for tt in TIMES:
                k = int(np.argmin(np.abs(np.asarray(f.t) - tt)))
                st = walker.joints(smp[k]["pose"], np.asarray(smp[k]["joints"], float))
                depth = float(walker.C.depth(st, a, b))
                rep = walker.C.check(st, margin=20.0)
                inset = any({c["a"], c["b"]} == {a, b} for c in rep["collisions"])
                ik = walker.P.solve(smp[k]["pose"])
                print(f"{name} t {f.t[k]:.3f} s: (i) mesh d {-depth:.4f} mm (<0 penetrating, survey placement), "
                      f"in collision list {inset}; (iii) IK cranks {np.round(np.asarray(ik.q), 3).tolist()} vs "
                      f"MuJoCo cranks {np.round(np.asarray(f.cranks[k]), 3).tolist()}", flush=True)


if __name__ == "__main__":
    main()
