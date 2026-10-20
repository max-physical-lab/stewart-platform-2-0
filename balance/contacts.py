"""Which contact proxies the plant needs: release it and see what meets.

The build gives stewart.xml its proxies (twin/proxies.py), paired with
nothing; this step, the last of `npm run space` (it needs the R1 ranges
twin/constrain.py writes), declares the pairs. It releases the plant
where it is likely to lose its drives (`scenarios`: at home, motion_space.json's
rest pose, each of the 63 sets of released drives, the others holding;
every drive at once at pose zero, where an unpowered machine boots, at every
pose the motion space certified (`certified`: each task's, the extents among
them) and along each axis from home, and at those turned 120° and 240° about
the machine's axis, walked to from home: the CAD is three-fold only to within
millimetres, so the turned cases are run, not assumed; and at the poses of
carried.json, an earlier space's, so a pair found there stays found whatever
the current search reaches: one this space refuses is said, and released as
near as home's line goes), records each
collapse until it rests (balance/collapse.py) and walks it through the
exact-mesh collider (space/trajectory.py): parts of two MJCF bodies that come
within MEET of each other, or intersect, put the pair of proxies covering
them in (of a proxy in pieces, the pieces within MEET of the other proxy
there: the parts lie in their union, so one is as close as the meshes).
Then it releases again with those pairs, until a pass adds none (a
fixed point): declared are the pairs whose meshes meet in these collapses.
A run is cut at its first state where two parts intersect whose proxies (or
the pieces of one that cover them) the model did not pair: it let them pass,
so what follows is not the machine's. The joints the model limits (their
ranges, twin/constrain.py: R1, R2) are its own stops; the collider judges
them by its swept table, and stops a run at any other joint past it.
The collider places the parts where the plant has them (its plate pose and
each leg's A, Rc, R1; the gimbal solved from them), on whichever crank branch.
Refuses: parts that meet with no proxy covering one (add a rule in
twin/proxies.py), a joint the model does not limit past its table, and a
collapse whose loops open (GAP_MM). A collapse need not come to rest: with
the released shafts free and no joint damping (balance/plant.py, the worst
case), one that ends hanging clear of every stop swings on like a pendulum;
the survey covers its first T_MAX and names it.

    uv run python -m balance.contacts
"""

from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from multiprocessing import get_context
from pathlib import Path

import mujoco
import numpy as np

from space.cores import workers
from space.limits import Limits
from space.trajectory import Walker, place
from twin.mjcf import check
from twin.proxies import covering, declare, pieces
from twin.space import Space

from .collapse import release
from .kin import pose_of, pose_rotation
from .plant import ASSETS, MM

MEET = 0.5  # mm: parts this close meet (balance/collapse.PATH: a contact between two samples);
# not the motion space's 1.5 mm clearance, which a collapse starting at its edge begins inside
GAP_MM = 1.0  # a leg's loop open wider than this: the model came apart, not a collapse (an impact
# at collapse speed opens the soft weld by about v·τ: 0.5 m/s × 2 ms = 0.5 mm, closed again in ~50 ms)
T_MAX = 3.0  # s for a collapse to come to rest
PASSES = 16  # a cap on the passes, not the answer (the fixed point is): 5a60ac8 needed all 8, the collision meshes more
AXES = ["x", "y", "z", "roll", "pitch", "yaw"]
REACH = [200, 200, 200, 60, 60, 90]  # mm, deg: past every axis's end from home
TURNS = (120.0, 240.0)  # deg about the machine's axis (world z through pose 0's center)
ALL = tuple(range(6))
CARRIED = Path(__file__).with_name("carried.json")  # an earlier space's poses: regression starts


def _turned(pose, deg: float) -> np.ndarray:
    """A pose turned about the machine's axis."""
    T = pose_rotation(0, 0, deg)
    return pose_of(T @ pose_rotation(*pose[3:]) @ T.T, T @ np.asarray(pose[:3], float))


def scenarios(space: dict, log=print) -> list[tuple[str, list, tuple]]:
    """(name, start pose (about zero), released legs: the others hold). A carried
    pose this space refuses is said (the earlier space certified it)."""
    home = np.array(space["home"]["pose"], float)
    out = [(f"home, {''.join(map(str, s))} released", list(home), s)
           for n in range(1, 7) for s in combinations(range(6), n)]
    out.append(("power cut at zero", [0.0] * 6, ALL))
    corners = sorted({tuple(float(x) for x in np.round(c["pose"], 3)) for c in space["certified"]})
    out += [(f"power cut at {list(p)}", list(p), ALL) for p in corners]
    carried = json.loads(CARRIED.read_text())["poses"]
    walk = Space()

    def reach(to) -> np.ndarray:  # as far as the machine goes from home toward `to`
        walk.reset()
        walk.segment(home)
        return walk.segment(to).pose

    try:
        for p in corners:
            out += [(f"power cut toward {list(p)} turned {deg:.0f}°", list(reach(aim)), ALL)
                    for deg in TURNS if not np.allclose(aim := _turned(p, deg), p, atol=0.01)]  # off the axis
        for p in carried:  # in the space (its own check): there; else as near as home's line goes, said
            walk.reset()
            stop = walk.check(p)
            if stop is not None:
                log(f"carried pose {p} is out of the motion space: {stop['text']}")
            out.append((f"power cut {'at' if stop is None else 'toward'} {p} (carried)",
                        list(p) if stop is None else list(reach(p)), ALL))
        for k, axis in enumerate(AXES):
            for sign in (-1, 1):
                to = home.copy()
                to[k] += sign * REACH[k]
                for deg in (0.0, *TURNS):
                    aim = _turned(to, deg) if deg else to
                    if deg and np.allclose(aim, to, atol=0.01):
                        continue  # z, yaw: along the axis
                    end, turn = reach(aim), f" turned {deg:.0f}°" if deg else ""
                    out += [(f"power cut at {f:.0%} of {'+-'[sign < 0]}{axis}{turn} from home",
                             list(home + f * (end - home)), ALL) for f in (0.5, 1.0)]
    finally:
        walk.close()
    return out


def _body(rig: dict, ids: dict) -> dict:
    """Catalog part name -> its MJCF body (twin/mjcf.py layout)."""
    out = {name: "plate" if name.startswith("platform/") else "world" for name in ids}
    by_id = {pid: name for name, pid in ids.items()}
    for g in rig["legs"]:
        for kin, pids in g["bodies"].items():
            for pid in pids:
                out[by_id[pid]] = f"{kin}{g['index']}"
    return out


def _run(job) -> dict:
    """One collapse in a worker process."""
    xml, legs, at = job
    plant, f = release(xml, at, legs, T_MAX)
    return {"poses": f.poses, "cranks": f.cranks, "lows": f.lows, "rest": f.rest, "t": f.t, "gaps": f.gaps,
            "qpos": f.qpos}


def _proxies(m, d, qpos, pa: str, pb: str) -> set:
    """The proxy pairs (geom names) for parts covered by pa and pb that meet
    at this state: the two geoms, or the pieces of a proxy in pieces within
    MEET of the other's (at least the closest)."""
    names = [m.geom(i).name for i in range(m.ngeom)]
    A, B = pieces(pa, names), pieces(pb, names)
    if len(A) == len(B) == 1:
        return {tuple(sorted((A[0], B[0])))}
    d.qpos[:] = qpos
    mujoco.mj_kinematics(m, d)
    far, fr = 10 * MEET * MM, np.zeros(6)
    dist = {(a, b): mujoco.mj_geomDistance(m, d, m.geom(a).id, m.geom(b).id, far, fr) for a in A for b in B}
    near = max(MEET * MM, min(dist.values())) + 1e-5  # 0.01 mm: float32 meshes
    return {tuple(sorted(k)) for k, v in dist.items() if v <= near}


_walker: Walker | None = None


def _start() -> None:
    global _walker
    _walker = Walker()


def enforced(m) -> list[str]:
    """The joints (rig names) the model limits itself: those twin/constrain.py
    gave a range (each joint's limit in joint_limits.json)."""
    return sorted({m.joint(j).name[:-1] for j in range(m.njnt) if m.jnt_limited[j]})


def _walk_one(job) -> list:
    run, handled, limited = job
    assert _walker is not None  # set by _start, the pool's initializer
    return _walker.run(run, MEET, limited, handled)


def walkers(n: int) -> ProcessPoolExecutor:
    """Processes that each hold a Walker (coal holds the GIL), for _walk; stale
    joint tables fail here, with their reason, not as a broken pool."""
    rig, catalog = (json.loads((ASSETS / f).read_text()) for f in ("rig.json", "catalog.json"))
    Limits(json.loads((ASSETS / "joint_limits.json").read_text()), rig, catalog)
    return ProcessPoolExecutor(n, mp_context=get_context("spawn"), initializer=_start)


def _walk(pool, runs: list, handled: list, limited: list) -> list:
    """The collider over every run."""
    return list(pool.map(_walk_one, [(r, handled, limited) for r in runs], chunksize=4))


def survey(xml: str, log=print) -> tuple[set, list]:
    """(declared proxy pairs, per scenario {name, pose, cranks, t}) at the fixed point."""
    rig = json.loads((ASSETS / "rig.json").read_text())
    ids = {e["name"]: e["id"] for e in json.loads((ASSETS / "catalog.json").read_text())["parts"]}
    names = [g.get("name") for g in ET.fromstring(xml).iter("geom") if g.get("name")]
    covered = {c for c in map(covering, ids) if c is not None}
    gone = sorted(s for s in covered if not pieces(s, names))
    if gone:  # twin/proxies.py has rules this build does not
        raise RuntimeError(f"stewart.xml has no proxy {', '.join(gone)}: run `npm run assets` (build, then space)")
    body, space = _body(rig, ids), json.loads((ASSETS / "motion_space.json").read_text())
    jobs = scenarios(space)
    ats = place([p for _, p, _ in jobs])
    pairs: set = set()
    tmp = ASSETS / "stewart.contacts.xml"  # beside motion_space.json and meshes/
    procs = workers()  # space/cores.py
    pool = walkers(procs)
    try:
        for n in range(PASSES):
            tmp.write_text(declare(xml, pairs))
            m = mujoco.MjModel.from_xml_path(str(tmp))
            d, limited = mujoco.MjData(m), enforced(m)
            with ProcessPoolExecutor(procs, mp_context=get_context("spawn")) as ex:
                falls = list(ex.map(_run, [(tmp, legs, at) for (_, _, legs), at in zip(jobs, ats)]))
            stems = {tuple(sorted(g.split(".")[0] for g in p)) for p in pairs}  # a piece's stem: its proxy
            handled = [[a, b] for a in ids for b in ids if a < b and (ca := covering(a)) and (cb := covering(b))
                       and tuple(sorted((ca, cb))) in stems]
            walked = _walk(pool, [[{"pose": p, "q": q} for p, q in zip(f["poses"], f["lows"])] for f in falls], handled, limited)
            new, missing = {}, {}  # pair -> why: the first collapse it met in
            for (name, _, _), f, run in zip(jobs, falls, walked):
                if not f["rest"]:
                    log(f"  {name}: not at rest after {T_MAX} s")
                cut = len(run)  # samples that are the machine's
                for k, (r, qpos, t) in enumerate(zip(run, f["qpos"], f["t"])):
                    passed = False
                    for h in r["hits"]:
                        if h["kind"] == "joint":
                            if h["joint"] not in limited:
                                raise RuntimeError(f"{name}: {h['joint']}{h['leg']} past its table, {h['qDeg']:.1f}° ({h['a']} × {h['b']})")
                            continue
                        if body[h["a"]] == body[h["b"]]:
                            continue  # one rigid MJCF body
                        pa, pb = covering(h["a"]), covering(h["b"])
                        if not (pa and pb):
                            missing.setdefault((h["a"], h["b"]), f"{name}, {h['d']:.2f} mm")
                        else:
                            prs = _proxies(m, d, qpos, pa, pb)
                            for pr in prs - pairs:
                                new.setdefault(pr, f"{name}, t {t:.2f} s: {h['a']} × {h['b']} {h['d']:.2f} mm")
                            passed |= h["d"] == 0 and not prs <= pairs
                    if passed:  # the model let them pass (the collider cuts only whole proxies it lacks)
                        cut = k + 1
                        break
                if max(f["gaps"][:cut]) > GAP_MM:  # as far as the run is the machine's
                    raise RuntimeError(f"{name}: a leg's loop opened {max(f['gaps'][:cut]):.2f} mm")
            log(f"pass {n + 1}: {len(jobs)} collapses, {len(new)} new pairs"
                + "".join(f"\n  {a} × {b} ({why})" for (a, b), why in sorted(new.items())))
            if missing:
                raise RuntimeError("parts meet with no proxy covering one (add a rule in twin/proxies.py):\n"
                                   + "\n".join(f"  {a} × {b} ({w})" for (a, b), w in sorted(missing.items())))
            if not new:
                return pairs, [{"name": nm, "pose": f["poses"][-1], "cranks": f["cranks"][-1], "t": f["t"][-1],
                                "gap": max(f["gaps"]), "rest": f["rest"]} for (nm, _, _), f in zip(jobs, falls)]
            pairs |= set(new)
    finally:
        pool.shutdown(cancel_futures=True)
        tmp.unlink(missing_ok=True)
    raise RuntimeError(f"no fixed point in {PASSES} passes: {sorted(pairs)}")


def main() -> None:
    path = ASSETS / "stewart.xml"
    signature = json.loads((ASSETS / "motion_space.json").read_text())["signature"]
    pairs, landed = survey(path.read_text())
    root = ET.fromstring(declare(path.read_text(), pairs))
    custom = root.find("custom")
    assert custom is not None, "stewart.xml has no <custom>"
    for t in custom.findall("text"):
        if t.get("name") == "contacts":
            custom.remove(t)
    ET.SubElement(custom, "text", name="contacts", data=signature)  # surveyed for this motion space
    ET.indent(root)
    tmp = path.with_name("stewart.contacts.xml")
    tmp.write_text(ET.tostring(root, encoding="unicode"))
    try:
        check(tmp)
    except Exception:
        tmp.unlink()
        raise
    os.replace(tmp, path)
    rested = [s for s in landed if s["rest"]]
    lowest, gap = min(rested, key=lambda s: s["pose"][2]), max(landed, key=lambda s: s["gap"])
    print(f"stewart.xml: {len(pairs)} contact pairs from {len(landed)} collapses; lowest rest "
          f"z {lowest['pose'][2]:.2f} mm ({lowest['name']}); loops open at most {gap['gap']:.2f} mm ({gap['name']}); "
          f"still moving at {T_MAX} s: {[s['name'] for s in landed if not s['rest']]}")


if __name__ == "__main__":
    main()
