"""On demand: release the plant where nobody commands it and see whether any part passes another.

Not a gate: nothing reads its result (plant, assetsfresh and the push gate do not). Run it on felix
after a change to the contact proxies (twin/proxies.py) or the model:

    sh tools/run.sh 2 uv run python -m evals.contacts

Released where it is likely to lose its drives (`scenarios`: at home, each of the 63 sets of released
drives, the others holding; every drive at once at pose zero, at every pose the motion space certified
and along each axis from home, those turned 120° and 240° about the machine's axis, and carried.json's).
Each run is sampled until it rests (evals/collapse.py) and walked through the exact-mesh collider
(space/trajectory.py). Refuses: two parts whose meshes intersect while their proxies do not collide or
are apart, or that press their proxies deeper than SINK_MM (REST_MM at rest: plant/through.py); parts
that meet with no proxy covering one; two bodies not collided without proof they cannot meet
(plant/through.py `apart`); a run whose loops open (GAP_MM). Its first T_MAX is checked.

    uv run python -m evals.contacts
"""

from __future__ import annotations

import json

from core.paths import joint_limits_json
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from pathlib import Path

import mujoco
import numpy as np

from core import procpool
from space.cores import workers
from space import limits_load
from space.trajectory import Walker, place
from twin.proxies import covering, pieces
from space.runtime import Space

from evals.collapse import release
from kin.crank import pose_of, pose_rotation
from core.paths import ASSETS
from plant.through import apart, judge, samples
from core.rig import rig_of

MEET = 0.5  # mm: parts this close meet (evals/collapse.PATH: a contact between two samples);
# not the motion space's 1.5 mm clearance, which a collapse starting at its edge begins inside
GAP_MM = 1.0  # a leg's loop open wider than this: the model came apart, not a collapse (an impact
# at collapse speed opens the soft weld by about v·τ: 0.5 m/s × 2 ms = 0.5 mm, closed again in ~50 ms)
T_MAX = 3.0  # s for a collapse to come to rest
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
    out = [
        (f"home, {''.join(map(str, s))} released", list(home), s)
        for n in range(1, 7)
        for s in combinations(range(6), n)
    ]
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
            out += [
                (f"power cut toward {list(p)} turned {deg:.0f}°", list(reach(aim)), ALL)
                for deg in TURNS
                if not np.allclose(aim := _turned(p, deg), p, atol=0.01)
            ]  # off the axis
        for p in carried:  # in the space (its own check): there; else as near as home's line goes, said
            walk.reset()
            stop = walk.check(p)
            if stop is not None:
                log(f"carried pose {p} is out of the motion space: {stop['text']}")
            out.append(
                (
                    f"power cut {'at' if stop is None else 'toward'} {p} (carried)",
                    list(p) if stop is None else list(reach(p)),
                    ALL,
                )
            )
        for k, axis in enumerate(AXES):
            for sign in (-1, 1):
                to = home.copy()
                to[k] += sign * REACH[k]
                for deg in (0.0, *TURNS):
                    aim = _turned(to, deg) if deg else to
                    if deg and np.allclose(aim, to, atol=0.01):
                        continue  # z, yaw: along the axis
                    end, turn = reach(aim), f" turned {deg:.0f}°" if deg else ""
                    out += [
                        (
                            f"power cut at {f:.0%} of {'+-'[sign < 0]}{axis}{turn} from home",
                            list(home + f * (end - home)),
                            ALL,
                        )
                        for f in (0.5, 1.0)
                    ]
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
    return {
        "poses": f.poses,
        "cranks": f.cranks,
        "lows": f.lows,
        "rest": f.rest,
        "t": f.t,
        "gaps": f.gaps,
        "qpos": f.qpos,
    }


_walker: Walker | None = None


def _start() -> None:
    global _walker
    _walker = Walker()


def enforced(m) -> list[str]:
    """The joints (rig names) the model limits itself: those space/constrain.py
    gave a range (each joint's limit in joint_limits JSON)."""
    return sorted({m.joint(j).name[:-1] for j in range(m.njnt) if m.jnt_limited[j]})


def _walk_one(job) -> list:
    run, handled, limited = job
    assert _walker is not None  # set by _start, the pool's initializer
    return _walker.run(run, MEET, limited, handled)


def walkers(n: int) -> ProcessPoolExecutor:
    """Processes that each hold a Walker (coal holds the GIL), for _walk; stale
    joint tables fail here, with their reason, not as a broken pool."""
    rig, catalog = rig_of(), json.loads((ASSETS / "catalog.json").read_text())
    limits_load.from_assets(rig, catalog)
    return procpool.pool(n, initializer=_start)


def _walk(pool, runs: list, handled: list, limited: list) -> list:
    """The collider over every run."""
    return list(pool.map(_walk_one, [(r, handled, limited) for r in runs], chunksize=4))


def survey(xml: Path, log=print) -> list:
    """Every scenario run and checked (the module's refusals): per run {name, pose, cranks, t, gap, rest, give}."""
    rig = rig_of()
    ids = {e["name"]: e["id"] for e in json.loads((ASSETS / "catalog.json").read_text())["parts"]}
    names = [g.get("name") for g in ET.parse(xml).iter("geom") if g.get("name")]
    covered = {c for c in map(covering, ids) if c is not None}
    gone = sorted(s for s in covered if not pieces(s, names))
    if gone:  # twin/proxies.py has rules this build does not
        raise RuntimeError(f"stewart.xml has no proxy {', '.join(gone)}: run `npm run assets` (build, then space)")
    m = mujoco.MjModel.from_xml_path(str(xml))
    table = json.loads(joint_limits_json().read_text())["table"]
    for (a, b), why in apart(m, rig, table).items():  # no pair left out unproven
        log(f"not collided: {a} × {b}: {why}")
    body, space = _body(rig, ids), json.loads((ASSETS / "motion_space.json").read_text())
    jobs = scenarios(space, log)
    ats = place([p for _, p, _ in jobs])
    d, limited = mujoco.MjData(m), enforced(m)
    handled = [[a, b] for a in ids for b in ids if a < b and covering(a) and covering(b)]  # the model holds every pair
    procs = workers()  # space/cores.py
    pool = walkers(procs)
    try:
        with procpool.pool(procs) as ex:
            runs = list(ex.map(_run, [(xml, legs, at) for (_, _, legs), at in zip(jobs, ats, strict=True)]))
        names_ = [n for n, _, _ in jobs]
        walked = _walk(pool, [samples(m, rig, f) for f in runs], handled, limited)
    finally:
        pool.shutdown(cancel_futures=True)
    out, bad, missing = [], [], {}
    for name, f, run in zip(names_, runs, walked, strict=True):
        give = judge(name, f, run, m, d, body, limited, bad, missing)
        if max(f["gaps"]) > GAP_MM:
            raise RuntimeError(f"{name}: a leg's loop opened {max(f['gaps']):.2f} mm")
        out.append(
            {
                "name": name,
                "pose": f["poses"][-1],
                "cranks": f["cranks"][-1],
                "t": f["t"][-1],
                "gap": max(f["gaps"]),
                "rest": f["rest"],
                "give": give,
            }
        )
    if missing:
        raise RuntimeError(
            "parts meet with no proxy covering one (add a rule in twin/proxies.py):\n"
            + "\n".join(f"  {a} × {b} ({w})" for (a, b), w in sorted(missing.items()))
        )
    if bad:
        raise RuntimeError("the model let parts pass:\n" + "\n".join(f"  {x}" for x in bad[:40]))
    return out


def main() -> None:
    landed = survey(ASSETS / "stewart.xml")
    rested = [s for s in landed if s["rest"]]
    lowest, gap = min(rested, key=lambda s: s["pose"][2]), max(landed, key=lambda s: s["gap"])
    give = max(landed, key=lambda s: s["give"])
    print(
        f"contacts hold {len(landed)} runs; lowest rest z {lowest['pose'][2]:.2f} mm ({lowest['name']}); "
        f"loops open at most {gap['gap']:.2f} mm ({gap['name']}); proxies give at most {give['give']:.2f} mm "
        f"({give['name']}); still moving at {T_MAX} s: {[s['name'] for s in landed if not s['rest']]}"
    )


if __name__ == "__main__":
    main()
