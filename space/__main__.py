"""The motion space's command line (uv run python -m space <command> …).

    collide cad | <pose> …   collision report at each pose from zero (pose 0):
                             part names, kinds, clearances (was design/collide.mjs)
"""

from __future__ import annotations

import sys
import time

from .collide import Collider
from .platform import Placement, Platform
from .scene import load_scene


def collide(args: list) -> None:
    scene = load_scene()
    t = time.perf_counter()
    C = Collider(scene)
    print(f"BVH {1e3 * (time.perf_counter() - t):.0f} ms, {len(C.pairs)} pairs")
    P, place = Platform(scene.rig), Placement(scene.rig)
    for arg in args:
        if arg == "cad":
            st = place.cad_state()
        else:
            pose = [float(x) for x in arg.split(",")]
            if len(pose) != 6:
                sys.exit(f"{arg}: want x,y,z,roll,pitch,yaw")
            P.reset()
            r = P.solve(pose)
            if not r.ok:
                print(f"{arg}: unreachable legs {[i for i, ok in enumerate(r.legs_ok) if not ok]}")
                continue
            st = place.pose_state(r)
        t = time.perf_counter()
        rep = C.check(st)
        print(f"\n== {arg}  ({1e3 * (time.perf_counter() - t):.0f} ms)  collisions {len(rep['collisions'])}, "
              f"min clearance {rep['min_clearance']:.2f} mm")
        for c in rep["collisions"]:
            print(f"  X {c['kind']:<11} {c['a']}  <->  {c['b']}  ({c['count']} segs)")
        for n in rep["near"][:8]:
            print(f"  ~ {n['kind']:<11} {n['a']}  <->  {n['b']}  {n['d']:.2f} mm")


if __name__ == "__main__":
    cmd, *rest = sys.argv[1:] or ["help"]
    if cmd == "collide":
        collide(rest)
    else:
        sys.exit(__doc__)
