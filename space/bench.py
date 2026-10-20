"""The motion space's costs (space/, workloads in space/benchwork.py): wall and
process CPU time per workload and per item. Scene loading, BVHs, a warm-up
walk and three checks (numba's compilation in a fresh checkout) are setup,
timed apart. (Until 2026-10-19 it ran the JS twin side by side: the numbers
are in docs/architecture.md.)

    uv run python -m space.bench [--quick] [--only a1,c,…] [--out bench.json]

  a1 report   the full collision report (every pair's meshes, no tables) at
              N poses near contact (where a walk from zero toward a seeded
              random target stops on the meshes) and N halfway there
  a2 check    the motion space's verdict at those poses (IK, joint tables,
              meshes), the design geometry (err null)
  a3 check+e  the same with the operational error ball (the machine's)
  b  ik       IK of all legs at M seeded poses, each from zero; b2 batched
              (Platform.solve_many)
  c  limits   the joint-limit sweep and the partner ranges (npm run limits)
  d  reach    npm run reach toward 4 targets: a walk from zero, then 12 slices
              (the machine's space, as the CLI's default)
  e  walks    6 walks from zero and 4 slices, design geometry: one definition
  f  home     the home tilt (24 walks from a base) at two z0, design geometry;
              f2 the machine's (the pipeline's 17 home jobs are these)
Writes design/out/bench.json and prints the table.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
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


def workloads(py, quick: bool) -> tuple:
    """[(name, label, items, call)], and the warm-up calls."""
    doc = inputs(py, quick)
    at = doc["near"] + doc["inside"]
    ik = W.ik_poses(200 if quick else 2000, SEED)
    reach, walks = (REACH[:1], WALKS[:2]) if quick else (REACH, WALKS)
    slices, z0s = (SLICES[:1], [20]) if quick else (SLICES, [20, 40])
    rows = [
        ("a1", f"report, {len(at)} poses", len(at), lambda: py.report(at)),
        ("a2", f"check, {len(at)} poses", len(at), lambda: py.check(at, "design")),
        ("a3", f"check + error, {len(at)} poses", len(at), lambda: py.check(at, "machine")),
        ("b", f"IK, {len(ik)} poses", len(ik), lambda: py.ik(ik)),
        ("b2", f"IK batched, {len(ik)} poses", len(ik), lambda: py.ik_many(ik)),
        ("c", "joint limits + partners", 1, py.limits),
        ("d", f"reach + error, {len(reach)} targets", len(reach), lambda: py.reach(reach, "machine")),
        ("e", f"{len(walks)} walks + {len(slices)} slices", len(walks) + len(slices),
         lambda: py.walks(walks, slices, "design")),
        ("f", f"home tilt, z0 {z0s}", len(z0s), lambda: py.home(z0s, "design")),
        ("f2", f"home tilt + error, z0 {z0s}", len(z0s), lambda: py.home(z0s, "machine")),
    ]
    warm = [lambda: py.report(at[:1]), *(lambda s=s: py.check(at[:2], s) for s in ("design", "machine"))]
    return [r for r in rows if not (quick and r[0] == "c")], warm


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="a few items each, no joint-limit sweep")
    ap.add_argument("--only", help="comma-separated workload names (a1,a2,…)")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    t, c = time.perf_counter(), time.process_time()
    py = W.Py()
    setup = {"ms": 1e3 * (time.perf_counter() - t), "cpuMs": 1e3 * (time.process_time() - c)}
    work, warm = workloads(py, a.quick)
    ms = [timed(f)[:2] for f in warm]  # every kernel compiled, every lazy structure built (no numba cache yet)
    setup["warmMs"], setup["warmCpuMs"] = sum(m[0] for m in ms), sum(m[1] for m in ms)
    rows, only = [], set(a.only.split(",")) if a.only else None
    for name, label, items, f in work:
        if only and name not in only:
            continue
        load0 = os.getloadavg()[0]
        ms, cpu, _ = timed(f)
        rows.append({"name": name, "label": label, "items": items, "load": [load0, os.getloadavg()[0]],
                     "ms": ms, "cpuMs": cpu})
        print(_line(rows[-1]), flush=True)
    doc = {"host": platform.node(), "cpus": os.cpu_count(), "quick": a.quick, "seed": SEED,
           "signature": py.signature(), "setup": setup, "rows": rows,
           "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(doc, indent=1))
    print(f"setup (scene, BVHs) + warm-up (3 checks): {setup['ms'] / 1e3:.1f} + {setup['warmMs'] / 1e3:.1f} s -> {a.out}")
    return doc


def _line(r) -> str:
    return (f"{r['name']:<3} {r['label']:<30} load {r['load'][0]:5.1f}  {r['ms'] / 1e3:8.2f} s "
            f"{r['cpuMs'] / 1e3:8.2f} cpu {r['ms'] / r['items']:9.2f} ms/it")


if __name__ == "__main__":
    np.set_printoptions(precision=4)
    main()
