"""The parity gate of the Python motion space against the JS one (until the JS
is gone): the two motion_space.json for the same geometry, and the JS's
walks of the Python tasks' certified paths (tests/js_certify.mjs).

    uv run python -m space.parity <python.json> <js.json> <tasks.json> <js_certify.json>

  signature  equal
  certified  every Python task's path walks to its end in the JS too, from
             zero, at the certify step, to the same pose (POSE): the extremes
             are certified by both
  extents    each a lower bound, so Python's at least the JS's (less SLACK);
             farther is the better search, listed
  home       the same z0; cone and area as two walks' stops agree (CONE, AREA)
  crank      the ctrlrange: listed (it follows the tasks' poses)
Exit 1 if a gate fails.
"""

from __future__ import annotations

import json
import sys

import numpy as np

POSE = 0.01  # mm / deg: a walk's end, the boundary's resolution (TOL) and its rounding
SLACK = 0.05  # mm / deg an extent may fall short of the JS's: two climbs' stops on one boundary
CONE, AREA = 0.02, 3e-3  # deg; relative
AXES = ["x", "y", "z", "roll", "pitch", "yaw"]


def gate(py: dict, js: dict, tasks: dict, walks: list) -> list:
    fails = []
    if py["signature"] != js["signature"] or tasks["signature"] != py["signature"]:
        fails.append(f"signature: python {py['signature']}, js {js['signature']}, tasks {tasks['signature']}")
    for t, w in zip(tasks["tasks"], walks):
        off = float(np.abs(np.subtract(w["pose"], t["pose"])).max())
        if w["reached"] < w["of"] or off > POSE:
            fails.append(f"certified {t['task']}: the JS walk reached {w['reached']}/{w['of']} "
                         f"({w['stop'] or 'free'}), {off:.4f} from the Python pose")
    print(f"{'axis':<6} {'python':>19} {'js':>19}   Δ (+: python farther)")
    for k, (p, j) in enumerate(zip(py["extents"], js["extents"])):
        lo, hi = j["min"] - p["min"], p["max"] - j["max"]
        print(f"{AXES[k]:<6} {p['min']:9.3f} {p['max']:9.3f} {j['min']:9.3f} {j['max']:9.3f}   {lo:+.3f} {hi:+.3f}"
              f"   by {p['by']['min']}/{p['by']['max']} vs {j['by']['min']}/{j['by']['max']}")
        for side, d in (("min", lo), ("max", hi)):
            if d < -SLACK:
                fails.append(f"extent {side} {AXES[k]}: python {p[side]}, js {j[side]} ({d:+.3f})")
    hp, hj = py["home"], js["home"]
    print(f"home   z0 {hp['pose'][2]} vs {hj['pose'][2]}, cone {hp['cone']} vs {hj['cone']}, "
          f"area {hp['area']} vs {hj['area']}")
    if hp["pose"] != hj["pose"] or abs(hp["cone"] - hj["cone"]) > CONE or abs(hp["area"] / hj["area"] - 1) > AREA:
        fails.append("home differs")
    for bp, bj in zip(hp["bases"], hj["bases"]):
        if bp["z0"] != bj["z0"] or ("cone" in bp) != ("cone" in bj) or (
                "cone" in bp and abs(bp["cone"] - bj["cone"]) > CONE):
            fails.append(f"home base z0 {bp['z0']}: {bp} vs {bj}")
    for leg, (p, j) in enumerate(zip(py["crank"], js["crank"])):
        print(f"crank {leg}  [{p['min']:9.3f} {p['max']:9.3f}]  js [{j['min']:9.3f} {j['max']:9.3f}]")
    return fails


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    py, js, tasks, walks = (json.loads(open(a, encoding="utf-8").read()) for a in sys.argv[1:])
    fails = gate(py, js, tasks, walks)
    print("\n".join(["", *fails]) if fails else "\nparity: pass")
    sys.exit(1 if fails else 0)
