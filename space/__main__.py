"""The motion space's command line (uv run python -m space <command> …).

    collide cad | <pose> …   collision report at each pose from zero (pose 0):
                             part names, kinds, clearances (was design/collide.mjs)
    limits [out.json]        sweep every joint's geometric range and the partners
                             of A and R3 at the clearance -> web/assets/joint_limits.json
                             (was design/limits.mjs)
    space [--workers N] [out.json]   the extremes and home -> web/assets/motion_space.json
                             (was design/space.mjs)
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from .collide import CLEAR, Collider
from .jsjson import pretty
from .limits import leg_signature, partner_signature, sweep_limits, sweep_partners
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


def _part(n: str) -> str:
    return n.replace("legs/leg_", "L", 1).replace("/", " ", 1) if n.startswith("legs/leg_") else n


def limits(args: list) -> None:
    out = Path(args[0]) if args else Path(__file__).resolve().parent.parent / "web" / "assets" / "joint_limits.json"
    scene = load_scene()
    C = Collider(scene)
    fmt = lambda e: f"{e['q']:.2f}° ({_part(e['a'])} × {_part(e['b'])})" if e else "free"  # noqa: E731
    t = time.perf_counter()
    table = sweep_limits(C, lambda leg, r: print(f"leg {leg} {r['joint']:<2}  min {fmt(r['min'])}  max {fmt(r['max'])}"))
    print(f"joints swept in {time.perf_counter() - t:.1f} s")
    t = time.perf_counter()
    partners = sweep_partners(C, Platform(scene.rig), CLEAR, lambda leg, r: print(
        f"leg {leg} {r['joint']:<2} partners  min {fmt(r['min'])}  max {fmt(r['max'])}"))
    print(f"partners swept in {time.perf_counter() - t:.1f} s")
    out.write_text(pretty({"signature": leg_signature(scene.rig), "table": table, "partners": {
        "signature": partner_signature(scene.rig, scene.catalog), "margin": CLEAR, "table": partners}}),
        encoding="utf-8")


if __name__ == "__main__":
    cmd, *rest = sys.argv[1:] or ["help"]
    if cmd == "collide":
        collide(rest)
    elif cmd == "limits":
        limits(rest)
    elif cmd == "space":
        from .pipeline import default_workers, motion_space
        n = default_workers()
        if "--workers" in rest:
            at = rest.index("--workers")
            if at + 1 >= len(rest) or not rest[at + 1].isdigit() or int(rest[at + 1]) < 1:
                sys.exit("--workers: a positive integer")
            n = int(rest[at + 1])
            del rest[at:at + 2]
        if len(rest) > 1 or any(a.startswith("-") for a in rest):
            sys.exit(__doc__)
        motion_space(n, *(Path(a) for a in rest))
    else:
        sys.exit(__doc__)
