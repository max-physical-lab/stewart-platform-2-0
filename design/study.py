"""Top-plate design study over (r, β) — plate joint radius and pair half-angle
— optionally with a crank extension e (design/study.mjs, on the Python
collider). Every design gets, in worker processes:
  coverage    design/coverage.py: rays through the task workspace,
              collisions, joint ranges, reach
  full model  metrics(): stiffness, acceleration, speed with the geared
              drives over the task poses (`full`) and the reached ones
              (`fullReach`). NOT PORTED YET (design/fullmodel.mjs waits
              for mech/'s dynamics): every result is then flagged
              `coverageOnly` and `npm run study` stays the JS's.
-> design/out/<out>.json, streamed to design/out/<out>.jsonl as results arrive.

    uv run python -m design.study --r 100:130:5 --beta 8:16:1 [--e 5:20:5] [--designs f.json]
        [--workers n] [--out study] [--dirs 20] [--seed 11] [--refine 3]
        [--coverage 1] [--full 1] [--home-only 0] [--reuse a.json,b.json] [--radius 140]

The flags are study.mjs's (its header has them in full): --reuse takes
coverage from earlier runs (.json/.jsonl, JS or Python) of the same design
on the same rays; --home-only 1: home pose only; --designs (JSON [{r, beta,
e?, radius?}]) replaces the grid; e is the total crank extension, at least
and by default the built one; --radius: every design's stock plate radius.
The built plate is the baseline. A design whose legs cannot close at home
is `infeasible`; a failed design makes the exit code 1; nothing is written
if every design failed. Output is JSON.stringify's, character for character.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from space.jsjson import stringify

from .cli import design_key, read_results, value_range
from .coverage import COVERAGE, directions, evaluate, reclassify
from .method.poses import reach_poses, task_poses

OUT = Path(__file__).resolve().parent / "out"
METRICS_PORTED = False  # metrics() below is a stub until design/fullmodel.py lands


def metrics(scene, rig: dict, poses: list) -> dict:
    """The full model (design/fullmodel.mjs fullModel) of a design scene at
    poses: {stiffT, stiffR, accT, accR, velT, velR, natural, inertia, …}."""
    raise NotImplementedError("the full model (design/fullmodel.mjs) is not ported yet: coverage only")


_W: dict = {}  # a worker's state: scene, joint table, rays, scenes per extension, BVHs


def _init(opts: dict, reuse) -> None:
    from space.limits import Limits
    from space.scene import ASSETS, load_scene
    scene = load_scene()
    table = json.loads((ASSETS / "joint_limits.json").read_text())
    # the built legs' tables serve every variant: e moves only A (unlimited), the plate moves no leg joint
    _W.update(scene=scene, limits=Limits(table, scene.rig), dirs=directions(opts["dirs"], opts["seed"]),
              opts=opts, reuse=reuse, extended={}, cache={})


def run(design: dict) -> dict:
    from space.collide import Collider

    from .variant import design_scene, extend
    scene, o = _W["scene"], _W["opts"]
    if design["e"] not in _W["extended"]:
        _W["extended"][design["e"]] = extend(scene, scene.rig, design["e"])
    d = design_scene(scene, design, _W["extended"][design["e"]])
    if d is None:
        return {"design": design, "infeasible": "leg cannot close at home"}
    t, out = time.time(), {"design": design, "plateRadius": d.plate_radius}
    prior = (_W["reuse"] or {}).get(design_key(design))
    if prior:
        out.update({k: prior[k] for k in COVERAGE if k in prior})
    elif o["coverage"]:
        C = Collider(d, cache=_W["cache"])
        out.update(evaluate(d.rig, C, _W["limits"], [] if o["homeOnly"] else _W["dirs"], o["refine"]))
        out["refine"] = o["refine"]
    if o["full"]:
        out["full"] = metrics(d, d.rig, task_poses(_W["dirs"]))
        if out.get("rays"):
            out["fullReach"] = metrics(d, d.rig, reach_poses(out["rays"]))
    elif o["coverageOnly"]:
        out["coverageOnly"] = True
    out["ms"] = round((time.time() - t) * 1000)
    return out


def _safe(design: dict) -> dict:
    try:
        return run(design)
    except Exception as e:  # noqa: BLE001 — a design's failure is its result
        return {"design": design, "error": f"{type(e).__name__}: {e}"}


def parse(argv: list) -> dict:
    a = {"e": "", "workers": str(max(1, (os.cpu_count() or 2) - 1)), "out": "study", "dirs": "20", "seed": "11",
         "refine": "3", "coverage": "1", "full": "1", "home-only": "0", "reuse": "", "radius": ""}
    for i in range(0, len(argv), 2):
        k = argv[i].removeprefix("--")
        if not argv[i].startswith("--") or i + 1 >= len(argv) or not (k in a or k in ("r", "beta", "designs")):
            raise ValueError(f"bad argument {argv[i]} (see the header of design/study.py)")
        a[k] = argv[i + 1]

    def num(k, lo):
        try:
            n = float(a[k])
        except ValueError:
            n = float("nan")
        if not (n.is_integer() and n >= lo):
            raise ValueError(f"--{k} {a[k]}")
        return int(n)
    if a.get("designs"):
        designs = [{"e": None, **d} for d in json.loads(Path(a["designs"]).read_text())]
    else:
        if not a.get("r") or not a.get("beta"):
            raise ValueError("need --r and --beta (or --designs)")
        es = value_range(a["e"], "e") if a["e"] else [None]
        designs = [{"r": r, "beta": b, "e": e} for e in es for r in value_range(a["r"], "r")
                   for b in value_range(a["beta"], "beta")]
    if a["radius"]:
        radius = float(a["radius"])
        if not radius > 0:
            raise ValueError(f"--radius {a['radius']}")
        designs = [{**d, "radius": radius} for d in designs]
    opts = {"dirs": num("dirs", 0), "seed": num("seed", 1), "refine": num("refine", 0), "coverage": bool(num("coverage", 0)),
            "full": bool(num("full", 0)), "homeOnly": bool(num("home-only", 0)), "coverageOnly": False}
    dirs = directions(opts["dirs"], opts["seed"])
    same = lambda x: (x.get("refine", 3) == opts["refine"] and len(x["rays"]) == len(dirs)  # noqa: E731
                      and all(abs(v - dirs[i][k]) < 1e-12 for i, r in enumerate(x["rays"]) for k, v in enumerate(r["dir"])))
    reuse, other = {}, 0  # design key -> an earlier result with full-ray coverage on the same rays
    for f in filter(None, a["reuse"].split(",")):
        for x in read_results(f):
            if x.get("rays"):
                if same(x):
                    reuse[design_key(x["design"])] = reclassify(x)
                else:
                    other += 1
    if other:
        print(f"--reuse: {other} results on other rays not reused")
    return {"designs": designs, "out": a["out"], "workers": num("workers", 1), "reuse": reuse or None, "opts": opts}


def fmt(res: dict) -> str:
    if res.get("error") or res.get("infeasible"):
        return res.get("error") or res["infeasible"]
    c, f = "", res.get("full")
    if "sMin" in res:
        if not res["rays"]:
            h = res["home"]["violation"]
            c = f"home {'clear' if not h else ' '.join([h.get('kind') or h['type'], h.get('a', ''), h.get('b', '')])} "
        else:
            c = (f"{'VALID' if res['valid'] else 'faults ' + str(res['faults'])} sMin {res['sMin']:.3f} "
                 f"σmin {res['sigmaMinWorst']:.2e} κ {res['kappaWorst']:.1f} ")
    if f:
        c += f"K {f['stiffT']:.2f} N/mm {f['stiffR']:.2f} N·m/° a {f['accT']:.1f} m/s² {f['accR']:.0f} rad/s² "
    return c + f"R {res['plateRadius']:.1f} ({res['ms']} ms)"


def main(argv: list) -> int:
    from space.scene import load_scene

    from .variant import current_design
    p = parse(argv)
    o = p["opts"]
    if o["full"] and not METRICS_PORTED:
        print("design.study: the full model is not ported yet (design/fullmodel.mjs): coverage only, "
              "results flagged coverageOnly", file=sys.stderr)
        o["full"], o["coverageOnly"] = False, True
    built = current_design(load_scene().rig)
    low = [d for d in p["designs"] if d["e"] is not None and not d["e"] >= built["e"]]
    if low:
        raise ValueError(f"e is the total extension, >= the built {built['e']} mm: {stringify(low[:3])}")
    queue = [{**built, "baseline": True}, *({**d, "e": built["e"] if d["e"] is None else d["e"]} for d in p["designs"])]
    OUT.mkdir(parents=True, exist_ok=True)
    stream, results = OUT / f"{p['out']}.jsonl", []
    stream.write_text("")

    def report(res):
        results.append(res)
        with stream.open("a") as fh:
            fh.write(stringify(res) + "\n")
        d = res["design"]
        print(f"[{len(results)}/{len(queue)}] e={d['e']} r={d['r']:.2f} β={d['beta']:.2f} {fmt(res)}", flush=True)
    if p["workers"] == 1:  # in this process: one thread, as study.mjs --workers 1
        _init(o, p["reuse"])
        for d in queue:
            report(_safe(d))
    else:
        ctx = mp.get_context("spawn")  # coal and numba state is not fork-safe
        with ProcessPoolExecutor(min(p["workers"], len(queue)), ctx, initializer=_init, initargs=(o, p["reuse"])) as ex:
            jobs = {ex.submit(_safe, d): d for d in queue}
            for job in as_completed(jobs):
                try:
                    report(job.result())
                except Exception as e:  # noqa: BLE001 — the worker is gone: its design is reported
                    report({"design": jobs[job], "error": f"worker died: {e}"})
    failed = sum(1 for r in results if r.get("error"))
    if failed == len(results):
        print("every design failed: nothing written", file=sys.stderr)
        return 1
    (OUT / f"{p['out']}.json").write_text(stringify(results))
    print(f"{len(results) - failed}/{len(results)} designs -> design/out/{p['out']}.json"
          + (f" ({failed} failed)" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
