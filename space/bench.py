"""Python (space/) against JS (web/collide, web/motion) on the same workloads,
side by side in one process each (space/benchwork.py, space/bench.mjs):
wall and process CPU time per workload, per item, and whether the answers
agree. Scene loading, BVHs, a warm-up walk and three checks (numba's
compilation in a fresh checkout) are setup, timed apart.

    uv run python -m space.bench [--js] [--quick] [--only a1,c,…] [--out bench.json]

  a1 report   the full collision report (every pair's meshes, no tables) at
              N poses near contact (where a walk from zero toward a seeded
              random target stops on the meshes) and N halfway there
  a2 check    the motion space's verdict at those poses (IK, joint tables,
              meshes), the design geometry (err null)
  a3 check+e  the same with the operational error ball (the machine's; the
              two bound the ball differently: Python to second order and
              past over the whole ball, JS first order at its 12 extremes)
  b  ik       IK of all legs at M seeded poses, each from zero; b2 batched
              (Python only: Platform.solve_many), checked against the JS's
  c  limits   the joint-limit sweep and the partner ranges (npm run limits)
  d  reach    npm run reach toward 4 targets: a walk from zero, then 12 slices
              (the machine's space, as the CLI's default)
  e  walks    6 walks from zero and 4 slices, design geometry: one definition
  f  home     the home tilt (24 walks from a base) at two z0, design geometry;
              f2 the machine's (the pipeline's 17 home jobs are these)
Without --js only the Python side runs. Interleaved per workload (which side
goes first alternates), so the load falls on both alike. Writes
design/out/bench.json and prints the table.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import time
from pathlib import Path

import numpy as np

from . import benchwork as W

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "bench.json"
POSES = ROOT / "design" / "out" / "bench_poses.json"
SEED = 2026
REACH = [[0, -60, 0, 0, 0, 0], [40, 0, 20, 0, 0, 0], [0, 0, 30, 0, 0, -40], [0, 0, 0, 25, 0, 0]]
WALKS = [[0, -60, 0, 0, 0, 0], [0, 0, 0, 25, 0, 0], [0, 0, 60, 0, 0, 0], [40, 0, 20, 0, 0, 0],
         [0, 0, 30, 0, 0, -40], [0, 0, 0, 0, 0, 170]]
SLICES = [[3, 1], [1, -1], [0, 1], [5, -1]]
BOUNDS = {"a3", "d", "f2"}  # the error ball: bounded differently (an agreement is not expected)


class Js:
    def __init__(self):
        self.p = subprocess.Popen(["node", "space/bench.mjs"], cwd=ROOT, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1)
        self.ready = json.loads(self.p.stdout.readline())

    def __call__(self, op, **a):
        self.p.stdin.write(json.dumps({"op": op, **a}) + "\n")
        r = json.loads(self.p.stdout.readline())
        if "error" in r:
            raise RuntimeError(f"bench.mjs {op}: {r['error']}")
        return r["ms"], r["cpuMs"], r["out"]

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)


def timed(f, *a):
    t, c = time.perf_counter(), time.process_time()
    out = f(*a)
    return 1e3 * (time.perf_counter() - t), 1e3 * (time.process_time() - c), out


def inputs(py, quick: bool) -> dict:
    """The seeded poses (cached in design/out/bench_poses.json for this space's signature)."""
    n = 3 if quick else 20
    key = {"signature": py.signature(), "seed": SEED, "n": n, "box": W.BOX.tolist()}
    try:
        doc = json.loads(POSES.read_text())
        cached = {k: v for k, v in doc.items() if k in key} == key
    except (OSError, ValueError):
        cached = False
    if not cached:
        t = time.perf_counter()
        doc = {**key, **W.poses(py, n, SEED)}
        POSES.parent.mkdir(parents=True, exist_ok=True)
        POSES.write_text(json.dumps(doc))
        print(f"poses: {len(doc['near'])} near contact from {len(doc['targets'])} walks, "
              f"{time.perf_counter() - t:.0f} s", flush=True)
    return doc


def workloads(py, quick: bool) -> list:
    """(name, label, items, python call, js op and args, agreement)."""
    doc = inputs(py, quick)
    at = doc["near"] + doc["inside"]
    ik = W.ik_poses(200 if quick else 2000, SEED)
    reach, walks = (REACH[:1], WALKS[:2]) if quick else (REACH, WALKS)
    slices, z0s = (SLICES[:1], [20]) if quick else (SLICES, [20, 40])
    rows = [
        ("a1", f"report, {len(at)} poses", len(at), lambda: py.report(at), ("report", {"poses": at}), W.agree_report),
        ("a2", f"check, {len(at)} poses", len(at), lambda: py.check(at, "design"),
         ("check", {"poses": at, "space": "design"}), W.agree_check),
        ("a3", f"check + error, {len(at)} poses", len(at), lambda: py.check(at, "machine"),
         ("check", {"poses": at, "space": "machine"}), W.agree_check),
        ("b", f"IK, {len(ik)} poses", len(ik), lambda: py.ik(ik), ("ik", {"poses": ik}), W.agree_ik),
        ("b2", f"IK batched, {len(ik)} poses", len(ik), lambda: py.ik_many(ik), ("ik", {"poses": ik}), W.agree_ik),
        ("c", "joint limits + partners", 1, py.limits, ("limits", {}), W.agree_limits),
        ("d", f"reach + error, {len(reach)} targets", len(reach), lambda: py.reach(reach, "machine"),
         ("reach", {"targets": reach, "space": "machine"}), W.agree_reach),
        ("e", f"{len(walks)} walks + {len(slices)} slices", len(walks) + len(slices),
         lambda: py.walks(walks, slices, "design"), ("walks", {"targets": walks, "slices": slices, "space": "design"}),
         lambda a, b: W.agree_walks(a, b, [axis for axis, _ in slices])),
        ("f", f"home tilt, z0 {z0s}", len(z0s), lambda: py.home(z0s, "design"),
         ("home", {"z0s": z0s, "space": "design"}), W.agree_home),
        ("f2", f"home tilt + error, z0 {z0s}", len(z0s), lambda: py.home(z0s, "machine"),
         ("home", {"z0s": z0s, "space": "machine"}), W.agree_home),
    ]
    warm = [("report", {"poses": at[:1]}), *(("check", {"poses": at[:2], "space": s}) for s in ("design", "machine"))]
    return [r for r in rows if not (quick and r[0] == "c")], warm


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--js", action="store_true", help="the JS side too (node space/bench.mjs)")
    ap.add_argument("--quick", action="store_true", help="a few items each, no joint-limit sweep")
    ap.add_argument("--only", help="comma-separated workload names (a1,a2,…)")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    t, c = time.perf_counter(), time.process_time()
    py = W.Py()
    setup = {"py": {"ms": 1e3 * (time.perf_counter() - t), "cpuMs": 1e3 * (time.process_time() - c)}}
    js = Js() if a.js else None
    if js:
        setup["js"] = {"ms": js.ready["setupMs"], "cpuMs": js.ready["setupCpuMs"]}
    work, warm = workloads(py, a.quick)
    for side, call in (("py", lambda op, **k: timed(getattr(py, op), *k.values())), ("js", js)):
        if call:  # every kernel compiled, every lazy structure built (a fresh checkout has no numba cache)
            ms = [call(op, **k)[:2] for op, k in warm]
            setup[side]["warmMs"], setup[side]["warmCpuMs"] = sum(m[0] for m in ms), sum(m[1] for m in ms)
    rows, only = [], set(a.only.split(",")) if a.only else None
    for n, (name, label, items, f, (op, args), agree) in enumerate(work):
        if only and name not in only:
            continue
        load0 = os.getloadavg()[0]
        sides = {}
        for side in (("py", "js") if n % 2 == 0 else ("js", "py")):
            if side == "py":
                ms, cpu, out = timed(f)
            elif js:
                ms, cpu, out = js(op, **args)
            else:
                continue
            sides[side] = {"ms": ms, "cpuMs": cpu, "out": out}
        row = {"name": name, "label": label, "items": items, "load": [load0, os.getloadavg()[0]],
               **{s: {k: v for k, v in d.items() if k != "out"} for s, d in sides.items()}}
        if js:
            pa, ja = sides["py"]["out"], sides["js"]["out"]
            ok, text = (False, f"{len(pa)} answers against {len(ja)}") if isinstance(pa, list) and \
                len(pa) != len(ja) else agree(pa, ja)
            row.update(agree=bool(ok), agreement=text, definition="error bounds differ" if name in BOUNDS else "same",
                       wall=sides["js"]["ms"] / sides["py"]["ms"], cpu=sides["js"]["cpuMs"] / sides["py"]["cpuMs"])
        rows.append(row)
        print(_line(row), flush=True)
    if js:
        js.close()
    doc = {"host": platform.node(), "cpus": os.cpu_count(), "quick": a.quick, "seed": SEED,
           "signature": py.signature(), "setup": setup, "rows": rows,
           "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(doc, indent=1))
    print("setup (scene, BVHs) + warm-up (3 checks):", ", ".join(
        f"{s} {d['ms'] / 1e3:.1f} + {d['warmMs'] / 1e3:.1f} s" for s, d in setup.items()), f"-> {a.out}")
    return doc


def _line(r) -> str:
    def side(s):
        d = r.get(s)
        return f"{d['ms'] / 1e3:8.2f} s {d['cpuMs'] / 1e3:8.2f} cpu {d['ms'] / r['items']:9.2f} ms/it" if d else ""
    head = f"{r['name']:<3} {r['label']:<30} load {r['load'][0]:5.1f}  py {side('py')}"
    if "js" not in r:
        return head
    mark = "same" if r["agree"] else "≠ (bounds)" if r["definition"] != "same" else "DIFF"
    return f"{head}  js {side('js')}  ×{r['wall']:5.2f} wall ×{r['cpu']:5.2f} cpu  {mark}: {r['agreement']}"


if __name__ == "__main__":
    np.set_printoptions(precision=4)
    main()
