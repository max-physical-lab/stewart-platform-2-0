"""The motion space's extremes and home -> motion_space JSON (generated in web/assets/) (after the limits sweep, part of
`npm run space`). Each pose axis and each crank angle, both ways, is climbed
from zero (space/extent.py: a local optimum, so a lower bound), in worker
processes:
  extents[axis]  {min, max, at, by, stop}: mm / deg, every other coordinate
                 free: the farthest certified pose ANY task reached (by:
                 which task; stop: what stopped it), so one task stuck at a
                 vertex does not hide another's farther pose
  crank[leg]     {min, max} deg: every crank angle seen at a certified pose
                 or an explorer's node, and at their images under the
                 machine's symmetries (space/symmetry.py: equivalent legs get
                 one range; `symmetries`, the ones the CAD has, at most six),
                 widened by CRANK_MARGIN — the MJCF ctrlrange
                 (space/constrain.py), a servo soft limit that must never be
                 tighter than a feasible command, never the feasibility test
  home           {pose, cone, area, worst, bases}: space/home.py — (0, 0, z0)
                 with the widest certified tilt cone, z0 on a 5 mm grid,
                 then ±1.25, ±2.5 mm around the best
  certified      [{by, pose}]: every task's certified pose (the extents are the
                 farthest of these), where evals/contacts.py cuts the power
  signature, margin, err: what it was computed for (space_signature)
Each extreme in three passes: the kinematic climb (IK and tables); with the
meshes at the scan step, its path walked again and the climb continued from
wherever that stops; then the whole path walked at the certify step. Each
task keeps that certified path from zero (`path`: what a consumer — space/audit.py's
oracle — re-walks to check the extreme). Beyond the climbs, random
trees (space/explore.py) and the symmetric images of every result seed them
again (space/reseed.py); a seed takes the kinematic climb's place.
home.balance (the balancer's tilt cap per ball) is a later step's
(control/envelope.py): it walks home through this file's space and adds the
key; this module writes home without it.
"""

from __future__ import annotations

import itertools
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from core import procpool
from core import paths
from .cleartables import require
from .collide import CLEAR, Collider
from .error import ERR
from .explore import explore, path_to
from .extent import AxisObjective, CrankObjective, climb, follow, here
from .home import best, tilt
from .jsjson import fixed, pretty
from .stops import stop_text
from . import limits_load
from .limits import Limits
from .scene import ASSETS, load_scene
from .reseed import EXPLORE_N, EXPLORERS, name, reseed
from .space import SCAN, Space, run, space_signature
from .symmetry import crank_at, symmetries

CRANK_MARGIN = 10  # deg beyond every crank angle seen (and its images): for what no run has seen
AXES = ["x", "y", "z", "roll", "pitch", "yaw"]
_space: Space | None = None
Task = tuple[str, int, int]  # (axis | crank, index, sign)


def _init():
    global _space
    scene = load_scene()
    limits = limits_load.from_assets(scene.rig, scene.catalog)
    _space = Space(scene.rig, Collider(scene), limits, err=ERR)


def _job(fn, state, args, kw):
    """One call of an extreme's climb in a worker (space/extent.py `here`'s contract) -> (its value, the state it left, its seconds)."""
    assert _space is not None
    t = time.perf_counter()
    P = _space.platform()
    P.restore(state)
    out = run(fn(_space, P, *args, **kw))
    return out, P.save(), time.perf_counter() - t


def _spread(pool, busy: list):
    """space/extent.py's `do` over the pool's workers: the calls run at once, their results come back in the calls' order; their seconds
    are added to busy."""

    def do(fn, state, calls, **kw):
        futs = [pool.submit(_job, fn, state, args, kw) for args in calls]
        yield  # a `do` is a generator
        done = [f.result() for f in futs]
        busy.append(sum(s for _, _, s in done))
        return [(out, end) for out, end, _ in done]

    return do


def _walked(do, P, state, path, **walk) -> dict:
    """follow(path) from `state`, run by `do`; P ends where it did."""
    [(f, end)] = run(do(follow, state, [(path,)], **walk))
    P.restore(end)
    return f


def _cut_walk(path, reached: int):
    """A walk cut short: the points it depended on (space/reseed.py same_walk). None for a walk that reached the path's end."""
    return [list(map(float, q)) for q in path[: reached + 2]] if reached < len(path) - 1 else None


def extreme(sp, kind: str, index: int, sign: int, seed=None, do=None) -> dict:
    """One extreme on space sp (three passes). seed: a path from zero (a symmetric
    image of another result's) to climb from, not the kinematic climb's. do: who runs its walks (space/extent.py `here`)."""
    t = time.perf_counter()
    obj = AxisObjective(index, sign) if kind == "axis" else CrankObjective(index, sign)
    P = sp.platform()
    do, zero = do or here(sp, P), P.save()
    kin = (
        {"path": [np.asarray(q, float) for q in seed], "value": None, "stop": None}
        if seed is not None
        else run(climb(sp, P, obj, do=do, meshes=False))
    )
    f = _walked(do, P, zero, kin["path"], step=SCAN)
    path, mesh = [*kin["path"][: f["reached"] + 1], f["pose"]], kin
    if seed is not None or f["reached"] < len(kin["path"]) - 1 or f["stop"]:
        # the meshes cut the kinematic optimum off, or a seed: an image is no optimum of its own
        mesh = run(climb(sp, P, obj, do=do, step=SCAN))
        path += mesh["path"][1:]
    c, certified = _walked(do, P, zero, path), path  # at the space's certify step
    if c["stop"] or c["reached"] < len(path) - 1:  # the scan stepped over something: climb on, certified
        fine = run(climb(sp, P, obj, h0=5, do=do))
        certified = [*path[: c["reached"] + 1], c["pose"], *fine["path"][1:]]
        c = {"stop": fine["stop"] or c["stop"]}
    value = obj.value(P)
    return {
        "value": sign * value,
        "pose": P.last().tolist(),
        "crankDeg": np.degrees(P.last_q()[:, 0]).tolist(),
        "path": [list(map(float, q)) for q in certified],
        "walk": _cut_walk(kin["path"], f["reached"]),
        "stop": c["stop"] or mesh["stop"],
        "ms": 1e3 * (time.perf_counter() - t),
        "passes": {
            "kinematic": None if kin["value"] is None else sign * kin["value"],
            "mesh": None if mesh["value"] is None else sign * mesh["value"],
            "certified": sign * value,
        },
    }


def _explore(n: int, seed: int) -> dict:
    """A random tree's best node per objective, with its path from zero."""
    t = time.perf_counter()
    e = explore(_space, n, seed)
    nodes = [
        {
            "pose": e["nodes"][k]["pose"].tolist(),
            "crankDeg": e["nodes"][k]["crankDeg"].tolist(),
            "path": [q.tolist() for q in path_to(e["nodes"], k)],
        }
        for k in e["best"]
    ]
    return {"nodes": nodes, "ms": 1e3 * (time.perf_counter() - t)}


def _base(z0: float) -> dict:
    assert _space is not None
    t = time.perf_counter()
    out = run(tilt(_space, _space.platform(), z0))
    return {**out, "ms": 1e3 * (time.perf_counter() - t)}


def _f(x) -> float:
    return float(fixed(x, 3))


def _label(kind: str, index: int, sign: int) -> str:
    return f"{'+' if sign > 0 else '-'}{AXES[index] if kind == 'axis' else f'crank {index}'}"


def _result(fut, what: str):
    try:
        return fut.result()
    except Exception as e:
        raise RuntimeError(f"motion space {what}: {e}") from e


def tasks_path() -> Path:
    """The current space's tasks file, <state>/space_tasks.json: `npm run space` writes it; audit and calibrate read it."""
    return paths.out_dir("space_tasks.json")


def in_assets(p) -> bool:
    """p lies in web/assets under any spelling (case on APFS, symlinks, `..`: the directories compared as
    files), or is a hard link of a file there."""
    p = Path(p).absolute()
    if not ASSETS.exists():
        return False
    if any(q.exists() and os.path.samefile(q, ASSETS) for q in (p, *p.parents)):
        return True
    return p.is_file() and any(f.is_file() and os.path.samefile(p, f) for f in ASSETS.iterdir())


def _is_doc(p: Path) -> bool:
    doc = ASSETS / "motion_space.json"
    return os.path.samefile(p, doc) if p.exists() and doc.exists() else in_assets(p) and p.name.lower() == doc.name


def unchanged(out: Path = ASSETS / "motion_space.json") -> bool:
    """The motion space at `out` is the one its inputs define now (space/signature.py assets_signature: the rig, catalog and
    joint tables, the collision meshes' key, CLEAR, ERR and SEARCH) and its tasks record is there: the search would remake it
    from the same inputs, so `npm run space` keeps it (an intended change of output bumps SEARCH; delete the file to remake it).
    A contact-proxy or MJCF change is not an input: it reruns build, constrain and the checks, not this hour-long search."""
    from .signature import assets_signature  # lazy: its numba closure loads only when the search is asked for

    try:
        doc = json.loads(out.read_text())
        return doc.get("signature") == assets_signature(out.parent) and tasks_path().is_file()
    except (OSError, ValueError, RuntimeError):
        return False


def _led(pool, kin: Space, task: Task, seed) -> dict:
    """One extreme led from this thread on the kinematic space kin, its walks in the pool's workers; ms: the workers' seconds."""
    busy: list = []
    r = extreme(kin, *task, seed, _spread(pool, busy))
    return {**r, "ms": 1e3 * sum(busy)}


def _pool(workers: int, extremes: int, explorers: int, t0: float, kin: Space):
    """The search's pool -> (submit, lead, close). submit(label, fn, *args): one job in a worker; lead(label, task, seed): one extreme, led by a
    thread here, its walks spread over the workers (a single climb is the search's longest chain: one worker alone ran it for 27 min).
    Both say when each lands: the results are read in submission order, so the log stayed empty until the first 22 tasks were all done
    (55 min with one worker, 12-13). close(failed): a failure does not wait for, or start, what is queued."""
    pool, threads = procpool.pool(workers, initializer=_init), ThreadPoolExecutor(extremes)
    done, sent = itertools.count(1), []

    def told(label: str, fut):
        sent.append(label)
        fut.add_done_callback(
            lambda f: (
                f.cancelled()
                or print(f"  [{next(done)}/{len(sent)}] {label} done at {time.perf_counter() - t0:.0f} s", flush=True)
            )
        )
        return fut

    def submit(label: str, fn, *args):
        return told(label, pool.submit(fn, *args))

    def lead(label: str, task: Task, seed=None):
        return told(label, threads.submit(_led, pool, kin, task, seed))

    def close(failed: bool = False):
        for p in (pool, threads):
            p.shutdown(wait=not failed, cancel_futures=failed)

    print(
        f"motion space: {workers} workers, {extremes} extreme searches, {explorers} explorers, then the home bases",
        flush=True,
    )
    return submit, lead, close


def motion_space(
    workers: int,
    out: str | Path = ASSETS / "motion_space.json",
    tasks_out: str | Path | None = None,
    explorers: int | None = None,
    explore_n: int | None = None,
) -> dict:
    """-> the motion_space JSON doc; tasks_out: every task's result with its
    certified path (space/audit.py puts them to the oracle; default
    <state>/space_tasks.json, or <out>.tasks JSON beside another out).
    explorers, explore_n (None: space/reseed.py's 6 × 400, the assets' search; its first trees are those):
    a wider search writes nowhere in web/assets and records its budget (`budget`) in both files."""
    if workers < 1:
        raise ValueError(f"workers {workers}: want ≥ 1")
    out = Path(out)
    budget = {
        "explorers": EXPLORERS if explorers is None else explorers,
        "explore_n": EXPLORE_N if explore_n is None else explore_n,
    }
    wide = (budget["explorers"], budget["explore_n"]) != (EXPLORERS, EXPLORE_N)
    tasks_out = Path(tasks_out) if tasks_out else tasks_path() if _is_doc(out) else out.with_suffix(".tasks.json")
    if wide and (in_assets(out) or in_assets(tasks_out)):
        raise ValueError(
            f"a wider search {budget} writes nowhere in web/assets (SEARCH versions the assets' own): {out}, {tasks_out}"
        )
    t0 = time.perf_counter()
    scene = load_scene()
    limits = json.loads(paths.joint_limits_json().read_text())
    Limits(limits_load.checked(limits), scene.rig, scene.catalog)  # stale tables: fail here, not as a broken pool
    require(scene, CLEAR)  # the clearance tables too: the search's verdicts are the host's
    tasks: list[Task] = [
        (kind, i, s) for kind, n in (("axis", 6), ("crank", len(scene.rig["legs"]))) for i in range(n) for s in (-1, 1)
    ]
    tasks.sort(key=lambda t: t[:2] != ("axis", 5))  # yaw is the long pole: first, so it overlaps the others
    G = symmetries(scene.rig)
    submit, lead, close = _pool(workers, len(tasks), budget["explorers"], t0, Space(scene.rig))
    try:
        ext = {task: lead(_label(*task), task) for task in tasks}
        trees = [
            submit(f"explorer {i + 1}", _explore, budget["explore_n"], i + 1) for i in range(budget["explorers"])
        ]  # first 6: the assets' own
        coarse = {z: submit(f"home base z0 {z}", _base, z) for z in range(0, 65, 5)}
        bases = []
        for z, fut in coarse.items():
            try:
                r = fut.result()
            except Exception as e:
                raise RuntimeError(f"motion space home base z0 {z}: {e}") from e
            bases.append(r)
            print(
                f"home z0 {z:>5}",
                f"unreachable: {stop_text(r['stop'])}"
                if "stop" in r
                else f"cone {r['cone']:.2f}° (φ {r['worst']['phi']}°: {stop_text(r['worst']['stop'])}), area {r['area']:.0f} deg²",
                f"{r['ms'] / 1000:.1f} s",
                flush=True,
            )
        z1 = best(bases)["z0"]
        fine = {
            z1 + d: submit(f"home base z0 {z1 + d}", _base, z1 + d) for d in (-2.5, -1.25, 1.25, 2.5) if z1 + d >= 0
        }
        results = []
        for task, fut in ext.items():
            try:
                r = {**fut.result(), "objective": task}
            except Exception as e:
                raise RuntimeError(f"motion space task {_label(*task)}: {e}") from e
            results.append(r)
            print(
                f"{_label(*task):<10} {r['value']:9.3f} (kinematic {r['passes']['kinematic']:.3f}, scan {r['passes']['mesh']:.3f}) {stop_text(r['stop'])} {r['ms'] / 1000:.1f} s",
                flush=True,
            )
        trees = [_result(f, f"explorer {i + 1}") for i, f in enumerate(trees)]
        nodes = [{**x, "label": f"explore {i + 1}.{k}"} for i, t in enumerate(trees) for k, x in enumerate(t["nodes"])]
        print(f"explorers: {len(nodes)} best nodes, {sum(t['ms'] for t in trees) / 1000:.0f} s", flush=True)

        def seeded(jobs: list[tuple[Task, int]]):
            futs = [lead(f"seeded {_label(*o)}", o, seed) for o, seed in jobs]
            return [_result(f, f"seeded task {_label(*o)}") for f, (o, _) in zip(futs, jobs, strict=True)]

        results = reseed(results, nodes, G, seeded, lambda o: _label(*o))
        bases = sorted(bases + [_result(f, f"home base z0 {z}") for z, f in fine.items()], key=lambda r: r["z0"])
    except BaseException:
        close(failed=True)  # not minutes of the other tasks first
        raise
    close()
    h = best(bases)
    home = {
        "pose": [0, 0, h["z0"], 0, 0, 0],
        "cone": _f(h["cone"]),
        "area": float(fixed(h["area"], 1)),
        "worst": {"phi": h["worst"]["phi"], "stop": stop_text(h["worst"]["stop"])},
        "bases": [
            {"z0": r["z0"], "stop": stop_text(r["stop"])}
            if "stop" in r
            else {"z0": r["z0"], "cone": _f(r["cone"]), "area": float(fixed(r["area"], 1))}
            for r in bases
        ],
    }
    print(f"home z0 {h['z0']} mm: cone {h['cone']:.2f}°, area {h['area']:.0f} deg²")
    extents = []
    for k in range(6):
        lo = hi = results[0]
        for r in results[1:]:
            lo = r if r["pose"][k] < lo["pose"][k] else lo
            hi = r if r["pose"][k] > hi["pose"][k] else hi
        extents.append(
            {
                "min": _f(lo["pose"][k]),
                "max": _f(hi["pose"][k]),
                "at": {"min": [_f(x) for x in lo["pose"]], "max": [_f(x) for x in hi["pose"]]},
                "by": {"min": _label(*lo["objective"]), "max": _label(*hi["objective"])},
                "stop": {"min": stop_text(lo["stop"]), "max": stop_text(hi["stop"])},
            }
        )
    seen = [
        [crank_at(g, r["crankDeg"], leg) for r in results + nodes for g in G] for leg in range(len(scene.rig["legs"]))
    ]
    crank = [{"min": _f(min(q) - CRANK_MARGIN), "max": _f(max(q) + CRANK_MARGIN)} for q in seen]
    doc = {
        "signature": space_signature(scene.rig, scene.catalog, limits, CLEAR, ERR),
        "margin": CLEAR,
        "err": ERR,
        "crankMargin": CRANK_MARGIN,
        "symmetries": [g.name for g in G],
        "extents": extents,
        "crank": crank,
        "home": home,
        "certified": [{"by": name(r, lambda o: _label(*o)), "pose": [_f(x) for x in r["pose"]]} for r in results],
    }
    head = {"budget": budget} if wide else {}  # a wider search's doc does not pass as the assets' own
    doc |= head
    out.write_text(pretty(doc), encoding="utf-8")
    tasks_out.parent.mkdir(parents=True, exist_ok=True)
    tasks_out.write_text(
        json.dumps(
            {
                "signature": doc["signature"],
                **head,
                "tasks": [
                    {
                        **{k: r[k] for k in ("value", "pose", "path", "passes", "ms")},
                        "task": name(r, lambda o: _label(*o)),
                        "stop": stop_text(r["stop"]),
                    }
                    for r in results
                ],
            }
        ),
        encoding="utf-8",
    )
    busy = sum(r["ms"] for r in results + bases + trees) / 1000
    print(f"motion space in {time.perf_counter() - t0:.0f} s ({workers} workers, busy {busy:.0f} s)")
    return doc
