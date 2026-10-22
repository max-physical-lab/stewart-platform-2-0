"""Top-plate design study over (r, β) — plate joint radius and pair half-angle
— optionally with a crank extension e (the Python port of design/study.mjs,
on coal). Every design gets, in worker processes:
  coverage    design/coverage.py: rays through the task workspace,
              collisions, joint ranges, reach
  full model  design/fullmodel.py: stiffness, acceleration, speed,
              gravity, resolution with the geared SERVO42D drives, worst
              case over the task poses (`full`) and, with coverage, over
              the poses the design reaches (`fullReach`: each ray's
              samples scaled by min(s_ray, 1))
-> design/out/<out>.json, streamed to design/out/<out>.jsonl as results arrive.

    uv run python -m design.study --r 100:130:5 --beta 8:16:1 [--e 5:20:5] [--designs f.json]
        [--workers n] [--out study] [--dirs 20] [--seed 11] [--refine 3]
        [--coverage 1] [--full 1] [--home-only 0] [--reuse a.json,b.json] [--radius 140]

--reuse: take coverage (geometry only) from earlier runs (.json/.jsonl) of
the same design instead of recomputing it — e.g. after a dynamics change;
only runs on the same rays (--dirs/--seed directions and --refine) are
taken. --home-only 1: coverage = the home pose only (one collision check; to
bracket the smallest collision-free β fast). A range is `v`, `v0:v1:dv` or
`a,b,c`; --designs (JSON [{r, beta, e?, radius?}]) replaces the grid; e is
the total crank extension, at least and by default the built one
(rig.crank_extension). --radius (mm): every design's plate disk (a stock
size) instead of the smallest one covering its mounts; the baseline is
always the built plate (rig.platform.radius). A design whose legs cannot
close at home is reported `infeasible`; any failed design makes the exit
code 1, and nothing is written if every design failed (an interrupted run
keeps what the .jsonl has). Costs: ~2–3 s CPU per design on 32 rays at
refine 3, ~12 s on 212 rays at refine 6, ~3 s more for a worker's first
design (its BVHs). Output is JSON.stringify's, character for character.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from space.jsjson import fixed, number, stringify

from .cli import OUT, design_key, read_results, value_range
from .coverage import COVERAGE, directions, evaluate, reclassify
from .method.pool import default_size
from .method.poses import reach_poses, task_poses
from .studypool import run_pool



def metrics(scene, rig: dict, poses: list) -> dict | None:
    """The full model (design/fullmodel.py) of a design scene at poses: {stiffT,
    stiffR, accT, accR, velT, velR, gravity, resT, resR, natural, inertia, …}
    (the mass properties need the parts where they are: rest applied)."""
    from .fullmodel import full_model
    from .ops import materialize
    return full_model(materialize(scene), scene.catalog, rig, _W["servo"], poses)


_W: dict = {}  # a worker's state: scene, joint table, rays, scenes per extension, BVHs


def _init(opts: dict, reuse) -> None:
    from space.bvh import BVHs
    from space.limits import Limits
    from space.scene import ASSETS, load_scene
    scene = load_scene()
    table = json.loads((ASSETS / "joint_limits.json").read_text())
    # the built legs' tables serve every variant: e moves only A (unlimited), the plate moves no leg joint
    _W.update(scene=scene, limits=Limits(table, scene.rig), dirs=directions(opts["dirs"], opts["seed"]),
              opts=opts, reuse=reuse, extended={}, cache=BVHs(),
              servo=json.loads((ASSETS / "servo.json").read_text())["params"])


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
        C = Collider(d.scene(), cache=_W["cache"])
        out.update(evaluate(d.rig, C, _W["limits"], [] if o["homeOnly"] else _W["dirs"], o["refine"]))
        out["refine"] = o["refine"]
    if o["full"]:
        out["full"] = metrics(d, d.rig, task_poses(_W["dirs"]))
        if out.get("rays"):
            out["fullReach"] = metrics(d, d.rig, reach_poses(out["rays"]))
    out["ms"] = round((time.time() - t) * 1000)
    return out


def _safe(design: dict) -> dict:
    try:
        return run(design)
    except Exception as e:  # noqa: BLE001 — a design's failure is its result
        return {"design": design, "error": f"{type(e).__name__}: {e}"}


def parse(argv: list) -> dict:
    a = {"e": "", "workers": str(default_size()), "out": "study", "dirs": "20", "seed": "11",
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
            "full": bool(num("full", 0)), "homeOnly": bool(num("home-only", 0))}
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
    built = current_design(load_scene().rig)
    low = [d for d in p["designs"] if d["e"] is not None and not d["e"] >= built["e"]]
    if low:
        raise ValueError(f"e is the total extension, >= the built {built['e']} mm: {stringify(low[:3])}")
    queue = [{**built, "baseline": True}, *({**d, "e": built["e"] if d["e"] is None else d["e"]} for d in p["designs"])]
    OUT.mkdir(parents=True, exist_ok=True)
    stream, results = OUT / f"{p['out']}.jsonl", []
    stream.write_text("", encoding="utf-8")

    def report(res):
        results.append(res)
        with stream.open("a", encoding="utf-8") as fh:
            fh.write(stringify(res) + "\n")
        d = res["design"]
        print(f"[{len(results)}/{len(queue)}] e={number(d['e'])} r={fixed(d['r'], 2)} β={fixed(d['beta'], 2)} {fmt(res)}",
              flush=True)
    if p["workers"] == 1:  # in this process: one thread, as study.mjs --workers 1
        _init(o, p["reuse"])
        for d in queue:
            report(_safe(d))
    else:
        run_pool(queue, p["workers"], _init, _safe, (o, p["reuse"]), report)
    failed = sum(1 for r in results if r.get("error"))
    if failed == len(results):
        print("every design failed: nothing written", file=sys.stderr)
        return 1
    (OUT / f"{p['out']}.json").write_text(stringify(results), encoding="utf-8")
    print(f"{len(results) - failed}/{len(results)} designs -> design/out/{p['out']}.json"
          + (f" ({failed} failed)" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
