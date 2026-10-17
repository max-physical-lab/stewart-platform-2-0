"""The motion space's extremes and home -> web/assets/motion_space.json (was
design/space.mjs + space_worker.mjs; after the limits sweep, part of
`npm run space`). Each pose axis and each crank angle, both ways, is climbed
from zero (space/extent.py: a local optimum, so a lower bound), in worker
processes:
  extents[axis]  {min, max, at, by, stop}: mm / deg, every other coordinate
                 free: the farthest certified pose ANY task reached (by:
                 which task; stop: what stopped it), so one task stuck at a
                 vertex does not hide another's farther pose
  crank[leg]     {min, max} deg: every crank angle seen at any task's
                 certified pose, widened by CRANK_MARGIN — the MJCF
                 ctrlrange (twin/constrain.py), a servo soft limit, never
                 the feasibility test
  home           {pose, cone, area, worst, bases}: space/home.py — (0, 0, z0)
                 with the widest certified tilt cone, z0 on a 5 mm grid,
                 then ±1.25, ±2.5 mm around the best
  signature, margin, err: what it was computed for (space_signature)
Each extreme in three passes: the kinematic climb (IK and tables); with the
meshes at the scan step, its path walked again and the climb continued from
wherever that stops; then the whole path walked at the certify step. Each
task keeps that certified path from zero (`path`: what a consumer — or the
JS, for parity — re-walks to check the extreme).
home.balance (the balancer's tilt cap per ball) is a later step's
(balance/envelope.py): it walks home through this file's space and adds the
key; this module writes home without it.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .collide import CLEAR, Collider
from .error import ERR
from .extent import AxisObjective, CrankObjective, climb, follow
from .home import best, tilt
from .jsjson import fixed, pretty
from .kinematic import stop_text
from .limits import Limits
from .scene import ASSETS, load_scene
from .space import SCAN, Space, run, space_signature

CRANK_MARGIN = 10  # deg beyond every crank angle seen: the search's spread (up to 7° across symmetric legs)
AXES = ["x", "y", "z", "roll", "pitch", "yaw"]
_space = None


def _init():
    global _space
    scene = load_scene()
    limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
    _space = Space(scene.rig, Collider(scene), limits, err=ERR)


def _extreme(kind: str, index: int, sign: int) -> dict:
    t, sp = time.perf_counter(), _space
    obj = AxisObjective(index, sign) if kind == "axis" else CrankObjective(index, sign)
    P = sp.platform()
    kin = run(climb(sp, P, obj, meshes=False))
    P.reset()
    f = run(follow(sp, P, kin["path"], step=SCAN))
    path, mesh = [*kin["path"][: f["reached"] + 1], f["pose"]], kin
    if f["reached"] < len(kin["path"]) - 1 or f["stop"]:  # the meshes cut the kinematic optimum off
        mesh = run(climb(sp, P, obj, step=SCAN))
        path += mesh["path"][1:]
    P.reset()
    c, certified = run(follow(sp, P, path)), path  # at the space's certify step
    if c["stop"] or c["reached"] < len(path) - 1:  # the scan stepped over something: climb on, certified
        fine = run(climb(sp, P, obj, h0=5))
        certified = [*path[: c["reached"] + 1], c["pose"], *fine["path"][1:]]
        c = {"stop": fine["stop"] or c["stop"]}
    value = obj.value(P)
    return {"value": sign * value, "pose": P.last().tolist(), "crankDeg": np.degrees(P.last_q()[:, 0]).tolist(),
            "path": [list(map(float, q)) for q in certified],
            "stop": c["stop"] or mesh["stop"], "ms": 1e3 * (time.perf_counter() - t),
            "passes": {"kinematic": sign * kin["value"], "mesh": sign * mesh["value"], "certified": sign * value}}


def _base(z0: float) -> dict:
    t = time.perf_counter()
    out = run(tilt(_space, _space.platform(), z0))
    return {**out, "ms": 1e3 * (time.perf_counter() - t)}


def _f(x) -> float:
    return float(fixed(x, 3))


def _label(kind, index, sign) -> str:
    return f"{'+' if sign > 0 else '-'}{AXES[index] if kind == 'axis' else f'crank {index}'}"


TASKS = Path(__file__).resolve().parent.parent / "design" / "out" / "space_tasks.json"


def motion_space(workers: int, out=ASSETS / "motion_space.json", tasks_out=None) -> dict:
    """-> the motion_space.json doc; tasks_out: every task's result with its
    certified path (space/parity.py checks them against the JS; default
    design/out/space_tasks.json, or <out>.tasks.json beside another out)."""
    if workers < 1:
        raise ValueError(f"workers {workers}: want ≥ 1")
    out = Path(out)
    tasks_out = Path(tasks_out) if tasks_out else TASKS if out == ASSETS / "motion_space.json" else out.with_suffix(".tasks.json")
    t0 = time.perf_counter()
    scene = load_scene()
    limits = json.loads((ASSETS / "joint_limits.json").read_text())
    Limits(limits, scene.rig, scene.catalog)  # stale tables: fail here, not as a broken pool
    tasks = [(kind, i, s) for kind, n in (("axis", 6), ("crank", len(scene.rig["legs"]))) for i in range(n)
             for s in (-1, 1)]
    pool = ProcessPoolExecutor(workers, mp.get_context("spawn"), initializer=_init)
    try:
        ext = {task: pool.submit(_extreme, *task) for task in tasks}
        coarse = {z: pool.submit(_base, z) for z in range(0, 65, 5)}
        bases = []
        for z, fut in coarse.items():
            try:
                r = fut.result()
            except Exception as e:
                raise RuntimeError(f"motion space home base z0 {z}: {e}") from e
            bases.append(r)
            print(f"home z0 {z:>5}", f"unreachable: {stop_text(r['stop'])}" if "stop" in r else
                  f"cone {r['cone']:.2f}° (φ {r['worst']['phi']}°: {stop_text(r['worst']['stop'])}), "
                  f"area {r['area']:.0f} deg²", f"{r['ms'] / 1000:.1f} s", flush=True)
        z1 = best(bases)["z0"]
        fine = [pool.submit(_base, z1 + d) for d in (-2.5, -1.25, 1.25, 2.5) if z1 + d >= 0]
        results = []
        for task, fut in ext.items():
            try:
                r = {**fut.result(), "objective": task}
            except Exception as e:
                raise RuntimeError(f"motion space task {_label(*task)}: {e}") from e
            results.append(r)
            print(f"{_label(*task):<10} {r['value']:9.3f} (kinematic {r['passes']['kinematic']:.3f}, "
                  f"scan {r['passes']['mesh']:.3f}) {stop_text(r['stop'])} {r['ms'] / 1000:.1f} s", flush=True)
        bases = sorted(bases + [f.result() for f in fine], key=lambda r: r["z0"])
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)  # not minutes of the other tasks first
        raise
    pool.shutdown()
    h = best(bases)
    home = {"pose": [0, 0, h["z0"], 0, 0, 0], "cone": _f(h["cone"]), "area": float(fixed(h["area"], 1)),
            "worst": {"phi": h["worst"]["phi"], "stop": stop_text(h["worst"]["stop"])},
            "bases": [{"z0": r["z0"], "stop": stop_text(r["stop"])} if "stop" in r else
                      {"z0": r["z0"], "cone": _f(r["cone"]), "area": float(fixed(r["area"], 1))} for r in bases]}
    print(f"home z0 {h['z0']} mm: cone {h['cone']:.2f}°, area {h['area']:.0f} deg²")
    extents = []
    for k in range(6):
        lo = hi = results[0]
        for r in results[1:]:
            lo = r if r["pose"][k] < lo["pose"][k] else lo
            hi = r if r["pose"][k] > hi["pose"][k] else hi
        extents.append({"min": _f(lo["pose"][k]), "max": _f(hi["pose"][k]),
                        "at": {"min": [_f(x) for x in lo["pose"]], "max": [_f(x) for x in hi["pose"]]},
                        "by": {"min": _label(*lo["objective"]), "max": _label(*hi["objective"])},
                        "stop": {"min": stop_text(lo["stop"]), "max": stop_text(hi["stop"])}})
    crank = [{"min": _f(min(r["crankDeg"][leg] for r in results) - CRANK_MARGIN),
              "max": _f(max(r["crankDeg"][leg] for r in results) + CRANK_MARGIN)}
             for leg in range(len(scene.rig["legs"]))]
    doc = {"signature": space_signature(scene.rig, scene.catalog, limits, CLEAR, ERR), "margin": CLEAR, "err": ERR,
           "crankMargin": CRANK_MARGIN, "extents": extents, "crank": crank, "home": home}
    out.write_text(pretty(doc), encoding="utf-8")
    tasks_out.parent.mkdir(parents=True, exist_ok=True)
    tasks_out.write_text(json.dumps({"signature": doc["signature"], "tasks": [
        {**{k: r[k] for k in ("value", "pose", "path", "passes", "ms")}, "task": _label(*r["objective"]),
         "stop": stop_text(r["stop"])} for r in results]}), encoding="utf-8")
    busy = sum(r["ms"] for r in results + bases) / 1000
    print(f"motion space in {time.perf_counter() - t0:.0f} s ({workers} workers, busy {busy:.0f} s)")
    return doc


def default_workers() -> int:
    return max(1, min(6, (os.cpu_count() or 2) - 1))
