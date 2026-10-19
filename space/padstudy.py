"""Padding against the certificates (space/pad.py, space/probe.py): what the
motion space loses and what a check costs.
    uv run python -m space.padstudy [--workers N] [--modes cert,pair,…] [out.json]
    uv run python -m space.padstudy --audit [--workers N] [study.json]
Per mode (cert: the certificates; world, pair, pieces: space/pad.py levels;
design: no error) and from pose 0 and home, each axis's certified slice
both ways (space/space.py slice, its last pass), the wall time of each, and
the time of single checks at the slices' interior samples. --audit: each
padded slice put to the oracle (space/oracle.py: the real ball sampled, the
exact check), from zero (through home for home's). Heavy: on felix
(tools/felix-run.sh). -> design/out/pad/study.json
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .collide import Collider
from .error import ERR
from .kinematic import stop_text
from .limits import Limits
from .scene import ASSETS, load_scene
from .space import Space

MODES = ["cert", "world", "pair", "pieces", "design"]
FROM = {"zero": [0, 0, 0, 0, 0, 0], "home": [0, 0, 30, 0, 0, 0]}
OUT = Path(__file__).resolve().parent.parent / "design" / "out" / "pad" / "study.json"
_S = {}


def space(mode: str) -> Space:
    if mode not in _S:
        if "scene" not in _S:
            sc = load_scene()
            _S["scene"], _S["C"] = sc, Collider(sc)
            _S["L"] = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), sc.rig, sc.catalog)
        sc = _S["scene"]
        _S[mode] = Space(sc.rig, _S["C"], _S["L"], err=None if mode == "design" else ERR,
                         pad=mode if mode in ("world", "pair", "pieces") else None)
    return _S[mode]


def task(mode: str, frm: str, axis: int, sign: int) -> dict:
    sp = space(mode)
    P = sp.platform()
    origin = np.array(FROM[frm], float)
    t = time.perf_counter()
    c = sp.check(P, origin)
    if c["stop"]:
        return {"mode": mode, "from": frm, "axis": axis, "sign": sign, "value": None, "stop": stop_text(c["stop"])}
    last = [y for y in sp.slice(P, axis, sign) if "value" in y][-1]
    wall = time.perf_counter() - t
    span = last["value"] - origin[axis]  # single checks along the slice's interior
    ts = []
    for f in np.linspace(0.1, 0.9, 5):
        x = origin.copy()
        x[axis] += f * span
        P.reset()
        if sp.check(P, x, meshes=False)["stop"]:
            continue
        a = time.perf_counter()
        sp.check(P, x)
        ts.append(time.perf_counter() - a)
    return {"mode": mode, "from": frm, "axis": axis, "sign": sign, "value": float(last["value"]),
            "stop": stop_text(last["stop"]), "wall_s": wall, "check_ms": 1e3 * float(np.median(ts)) if ts else None}


def _run(args):
    return task(*args)


def audit_one(r: dict) -> dict:
    from .oracle import Oracle
    if "oracle" not in _S:
        _S["oracle"] = Oracle()
    end = np.array(FROM[r["from"]], float)
    end[r["axis"]] = r["value"]
    path = [np.zeros(6)] + ([np.array(FROM["home"], float)] if r["from"] == "home" else []) + [end]
    why, worst, m = _S["oracle"].path(path, skip=len(path) - 2)
    return {**r, "oracle": why, "worst": worst, "samples": m}


def audit(path: Path, workers: int) -> None:
    rows = [r for r in json.loads(path.read_text()) if r["mode"] in ("world", "pair", "pieces") and r["value"] is not None]
    out = []
    with ProcessPoolExecutor(workers) as ex:
        for r in ex.map(audit_one, rows):
            out.append(r)
            print(f"{r['mode']:<7} {r['from']:<5} {'xyzRPY'[r['axis']]}{'+' if r['sign'] > 0 else '-'} "
                  f"least {r['worst']:.3f} mm  {r['samples']} samples  {r['oracle'] or 'clean'}", flush=True)
    path.with_name("audit.json").write_text(json.dumps(out, indent=1))
    print(f"{sum(r['oracle'] is not None for r in out)} of {len(out)} padded claims fail the oracle")


def main(argv: list) -> None:
    workers, modes, out, check = 2, MODES, OUT, False
    while argv:
        a = argv.pop(0)
        if a == "--audit":
            check = True
        elif a == "--workers":
            workers = int(argv.pop(0))
        elif a == "--modes":
            modes = argv.pop(0).split(",")
        else:
            out = Path(a)
    if check:
        return audit(out, workers)
    jobs = [(m, f, ax, s) for m in modes for f in FROM for ax in range(6) for s in (-1, 1)]
    jobs.sort(key=lambda j: j[0] != "cert")  # the slowest first
    res = []
    with ProcessPoolExecutor(workers) as ex:
        for r in ex.map(_run, jobs):
            res.append(r)
            print(f"{r['mode']:<7} {r['from']:<5} {'xyzRPY'[r['axis']]}{'+' if r['sign'] > 0 else '-'} "
                  f"{r['value'] if r['value'] is None else round(r['value'], 2)!s:>8}  "
                  f"{r.get('wall_s', 0):6.1f} s  {r.get('check_ms') or 0:6.2f} ms  {r['stop']}", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
