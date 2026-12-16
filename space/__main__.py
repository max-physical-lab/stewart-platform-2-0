"""The motion space's command line (uv run python -m space <command> …).

collide cad | <pose> …   collision report at each pose from zero (pose 0):
                         part names, kinds, clearances
limits [out JSON]        sweep every joint's geometric range and the partners
                         of A and R3 at the clearance -> joint_limits JSON (generated in web/assets/)
clearance [--workers N]  the two-joint clearance tables of every relative-DOF-2
                         pair -> web/assets/clearance.npz (space/cleartables.py; kept
                         when the file was made from the same inputs and code)
space [--workers N] [out JSON]   the extremes and home -> motion_space JSON (generated in web/assets/)
                         --explorers K --explore-n N: K random trees of
                         N steps each (default K 6, N 400: the assets' search; trees 1–6 are its
                         trees, grown further); another K or N writes nowhere in web/assets
reach <pose> [--kinematic] [--no-err]   walk from zero (pose 0) straight to the
                         pose: where it stops and why; then from there each
                         axis's feasible interval (slice: certified, or IK and
                         tables only with --kinematic); the machine's space
                         (the operational error), or the design's geometry
                         with --no-err
"""

from __future__ import annotations


from core.paths import joint_limits_json
import json
import math
import os
import sys
import time
from pathlib import Path

from source import provenance

from .collide import CLEAR, Collider
from .jsjson import pretty
from .limits import leg_signature, partner_signature, sweep_limits, sweep_partners
from .terms import limits_terms
from .tracked_platform import Placement, Platform
from .scene import load_scene

DEFAULT_LIMITS = joint_limits_json()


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
        print(
            f"\n== {arg}  ({1e3 * (time.perf_counter() - t):.0f} ms)  collisions {len(rep['collisions'])}, min clearance {rep['min_clearance']:.2f} mm"
        )
        for c in rep["collisions"]:
            print(f"  X {c['kind']:<11} {c['a']}  <->  {c['b']}  ({c['count']} segs)")
        for n in rep["near"][:8]:
            print(f"  ~ {n['kind']:<11} {n['a']}  <->  {n['b']}  {n['d']:.2f} mm")


def _part(n: str) -> str:
    return n.replace("legs/leg_", "L", 1).replace("/", " ", 1) if n.startswith("legs/leg_") else n


def limits(args: list) -> None:
    out = Path(args[0]) if args else DEFAULT_LIMITS
    scene = load_scene()
    C = Collider(scene)
    fmt = lambda e: f"{e['q']:.2f}° ({_part(e['a'])} × {_part(e['b'])})" if e else "free"
    t = time.perf_counter()
    table = sweep_limits(
        C, lambda leg, r: print(f"leg {leg} {r['joint']:<2}  min {fmt(r['min'])}  max {fmt(r['max'])}")
    )
    print(f"joints swept in {time.perf_counter() - t:.1f} s")
    t = time.perf_counter()
    partners = sweep_partners(
        C,
        Platform(scene.rig),
        CLEAR,
        lambda leg, r: print(f"leg {leg} {r['joint']:<2} partners  min {fmt(r['min'])}  max {fmt(r['max'])}"),
    )
    print(f"partners swept in {time.perf_counter() - t:.1f} s")
    out.write_text(
        pretty(
            {
                "signature": leg_signature(scene.rig),
                "table": table,
                "partners": {
                    "signature": partner_signature(scene.rig, scene.catalog),
                    "margin": CLEAR,
                    "table": partners,
                },
            }
        ),
        encoding="utf-8",
    )
    if out == DEFAULT_LIMITS:  # the asset: who swept it, under which terms (source/provenance.py)
        provenance.record(out.name, "space limits", "npm run limits", ["space/limits.py"], [], limits_terms())


def reach(args: list) -> None:
    from .error import ERR
    from .jsjson import fixed
    from .stops import stop_text
    from .space import Space

    flags = {"--kinematic", "--no-err"}
    rest = [a for a in args if a not in flags]
    try:
        pose = [float(x) for x in rest[0].split(",")] if len(rest) == 1 else []
    except ValueError:
        pose = []
    if len(pose) != 6 or not all(map(math.isfinite, pose)):
        sys.exit("usage: python -m space reach x,y,z,roll,pitch,yaw [--kinematic] [--no-err]")
    kin_only, err = "--kinematic" in args, None if "--no-err" in args else ERR
    scene = load_scene()
    from . import limits_load

    limits = limits_load.from_assets(scene.rig, scene.catalog)
    sp = Space(scene.rig, None if kin_only else Collider(scene), limits, err=err)
    P, f = sp.platform(), lambda x: fixed(x, 3)
    t = time.perf_counter()
    r = sp.segment(P, pose)
    print(
        f"stopped at u = {f(r['u'])}: [{','.join(map(f, r['pose']))}]\n  {stop_text(r['stop'])}"
        if r["stop"]
        else f"reached [{','.join(map(f, r['pose']))}]"
    )
    note = ("   (kinematic only)" if kin_only else "") + (f"   (error {err['e']} mm)" if err else "")
    print(f"\naxis        min                                  max{note}")
    for k, name in enumerate(["x mm", "y mm", "z mm", "roll°", "pitch°", "yaw°"]):
        lo, hi = ([y for y in sp.slice(P, k, sign) if "value" in y][-1] for sign in (-1, 1))
        print(
            f"{name:<7} {f(lo['value']):>9}  {stop_text(lo['stop'])[:26]:<26}  {f(hi['value']):>9}  {stop_text(hi['stop'])}"
        )
    print(f"\n{time.perf_counter() - t:.1f} s")


if __name__ == "__main__":
    cmd, *rest = sys.argv[1:] or ["help"]
    if cmd == "collide":
        collide(rest)
    elif cmd == "limits":
        limits(rest)
    elif cmd == "reach":
        reach(rest)
    elif cmd in ("space", "clearance"):
        from .cores import workers
        from .pipeline import motion_space, unchanged

        def flag(name):
            if name not in rest:
                return None
            at = rest.index(name)
            if at + 1 >= len(rest) or not (rest[at + 1].isascii() and rest[at + 1].isdigit()) or int(rest[at + 1]) < 1:
                sys.exit(f"{name}: a positive integer")
            v = int(rest[at + 1])
            del rest[at : at + 2]
            return v

        n = flag("--workers")
        trees, steps = flag("--explorers"), flag("--explore-n")
        budget = trees is not None or steps is not None
        if (
            len(rest) > (1 if cmd == "space" else 0)
            or any(a.startswith("-") for a in rest)
            or (budget and cmd != "space")
        ):
            sys.exit(__doc__)
        if cmd == "clearance":
            from source import kept

            from .cleartables import FILE, build, signature
            from .clearstamp import ROOT as ROOT_CLEAR, clearance_terms
            from .scene import ASSETS, load_scene

            def made() -> str:
                scene = load_scene()
                return signature(scene.rig, scene.catalog, CLEAR)

            r: dict = {}
            copied = kept.make("clearance.npz", [ASSETS / FILE], made, lambda: r.update(build(n or workers(), CLEAR)))
            # the tables' record, built or kept: the freshness judge refuses them when their code changes (#216)
            provenance.record(
                "clearance.npz", "space clearance", "npm run clearance", [ROOT_CLEAR], [], clearance_terms(CLEAR)
            )
            if copied:
                pass  # (kept.make said where from)
            elif r.get("skipped"):
                print(
                    f"{r['tables']} tables up to date in {r['path']} (their inputs unchanged; delete it to remake them)"
                )
            else:
                print(f"{r['tables']} tables, {r['nodes']} nodes, {r['queries']} queries in {r['seconds']:.0f} s")
        else:
            out = {"out": Path(rest[0])} if rest else {}
            if rest or budget:
                motion_space(n or workers(), **out, explorers=trees, explore_n=steps)
            elif unchanged():
                print(
                    "motion space up to date in web/assets/motion_space.json (its inputs unchanged; delete it to remake it)"
                )
            else:  # the assets' own search: made once per signature on this machine (source/kept.py)
                from source import kept

                from .pipeline import tasks_path
                from .scene import ASSETS
                from .signature import assets_signature
                from .space import search_code

                def judged(
                    entry: Path,
                ) -> bool:  # the judge's own test of a stored search (space/signature.py): not the code that made it
                    try:
                        return (
                            json.loads((entry / "motion_space.json").read_text()).get("signature") == assets_signature()
                        )
                    except (OSError, ValueError):
                        return False

                # the shared cache's key carries the search's code (#832: the judge above does not): an entry is never reused across code,
                # except by a deploy's build (deploy/build-assets.sh), which takes what the judge takes, as its harvest of a kept set does
                kept.make(
                    "motion_space.json",
                    [ASSETS / "motion_space.json", tasks_path()],
                    lambda: [assets_signature(), search_code()],
                    lambda: motion_space(n or workers()),
                    accept=judged if os.environ.get("SP2_KEPT_BY_JUDGE") else None,
                )
    else:
        sys.exit(__doc__)
