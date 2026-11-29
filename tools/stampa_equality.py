"""Stamp A equality residual (untracked): at t = 0.33 and 0.53 s of each j21 row's drag (60 N, the row's point and direction),
the loop opening (the gate's loops_open, mm) and the largest equality constraint force (N, all `connect` rows), from
MuJoCo's own state. Usage: uv run python -I tools/stampa_equality.py"""

import sys
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS  # noqa: E402

ROWS = {"a leg3/leg4": (np.array([-50.0, -86.6]), np.array([0.87, -0.5])),
        "b leg5 clamp/plate": (np.array([50.0, -86.6]), np.array([0.5, -0.87]))}
TIMES = (0.33, 0.53)


def equality_force(m, d) -> float:
    mujoco.mj_forward(m, d)
    rows = d.efc_type == mujoco.mjtConstraint.mjCNSTR_EQUALITY
    return float(np.max(np.abs(d.efc_force[rows]))) if rows.any() else 0.0


def main() -> None:
    xml = ASSETS / "stewart.xml"
    for name, (point, u) in ROWS.items():
        plant, f = drag(xml, point, DRAG_N * np.r_[u, 0.0], max(TIMES) + 0.05, max(TIMES) + 0.05)
        m, d = plant.m, plant.d
        for tt in TIMES:
            k = int(np.argmin(np.abs(np.asarray(f.t) - tt)))
            d.qpos[:] = np.asarray(f.qpos[k], float)
            force = equality_force(m, d)
            print(f"{name} t {f.t[k]:.3f} s: loops open {float(f.gaps[k]):.4f} mm, max connect force {force:.3f} N, "
                  f"plate pose {np.round(np.asarray(f.poses[k]), 3).tolist()}", flush=True)


if __name__ == "__main__":
    main()
