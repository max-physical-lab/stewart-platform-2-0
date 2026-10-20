"""Hammer-tap sweeps on the held plate (host/tapstudy.py) at several poses.

    uv run python -m host.tapsweep ladder [--poses a.json] [--only home,…] [--dirs +x,…] [--seed s] [--shard i/k] [-j N] [-o DIR]
    uv run python -m host.tapsweep modal  [--poses a.json] [--only …] [-j N] [-o DIR]

ladder: per pose × direction (DIRS), the impulse J climbs a grid ×√2 from its
start (host/kinds.py LIMITS: 20 N·s, 2 N·m·s at most) to EXTRA rungs past the
first trial that fails (host/response.py: a fault, out of the space, not
settled), then BISECT bisections between the last pass and the first fail:
every rung's metrics -> DIR/ladders.json, its trace (host/tapstudy.py's
columns, 1 ms for the first DENSE s, then every SPARSE s) -> DIR/traces.npz.
modal: per pose, small taps in the six generalized directions (force x y z at
the plate's top center, torque roll pitch yaw) at two sizes (linearity), full
1 ms traces of MODAL_T s -> DIR/modal.npz, for host/tapmodes.py.
Poses: POSES (offsets from home: mm, deg) and any --poses file {name: offset, or
{off, dirs: {name: a disturb's fields}}: directions of that pose's own, laddered too}.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from space.cores import count, workers

from . import tapstudy as S
from .kinds import Refused

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "taps"
SEED, HORIZON, MODAL_T = 1, 7.0, 1.5  # s
STEP, EXTRA, BISECT = 2 ** 0.5, 2, 3
DENSE, SPARSE = 0.3, 5e-3  # s
START = {"force": 0.05, "torque": 0.005, "push": 2.0}  # N·s, N·m·s, N (a held push's level): the grids' starts
TOP = {"force": 20.0, "torque": 2.0, "push": 300.0}
F, M = START["force"], START["torque"]
DIRS = {
    "+x": {"kind": "tap", "at": [0, 0], "dir": [1, 0, 0]}, "-x": {"kind": "tap", "at": [0, 0], "dir": [-1, 0, 0]},
    "+y": {"kind": "tap", "at": [0, 0], "dir": [0, 1, 0]}, "-y": {"kind": "tap", "at": [0, 0], "dir": [0, -1, 0]},
    "+z": {"kind": "tap", "at": [0, 0], "dir": [0, 0, 1]}, "-z": {"kind": "tap", "at": [0, 0], "dir": [0, 0, -1]},
    "-z @x110": {"kind": "tap", "at": [110, 0], "dir": [0, 0, -1]},
    "-z @y110": {"kind": "tap", "at": [0, 110], "dir": [0, 0, -1]},
    "roll": {"kind": "twist", "axis": "roll"}, "pitch": {"kind": "twist", "axis": "pitch"},
    "yaw": {"kind": "twist", "axis": "yaw"},
}
PUSH = {  # held pushes (1 s): a static load is where a singular pose needs the most torque (τ = Jq⁻ᵀw); not in the default set
    "push +x": {"kind": "push", "at": [0, 0], "dir": [1, 0, 0], "hold": 1.0},
    "push +y": {"kind": "push", "at": [0, 0], "dir": [0, 1, 0], "hold": 1.0},
    "push -z": {"kind": "push", "at": [0, 0], "dir": [0, 0, -1], "hold": 1.0},
    "push -z @x110": {"kind": "push", "at": [110, 0], "dir": [0, 0, -1], "hold": 1.0},
}
MODAL = (("fx", "+x"), ("fy", "+y"), ("fz", "+z"), ("mx", "roll"), ("my", "pitch"), ("mz", "yaw"))
MODAL_SIZES = (1.0, 4.0)  # × the grid's start
POSES = {  # offsets from home (0, 0, 30, 0, 0, 0): mm, deg
    "home": [0, 0, 0, 0, 0, 0], "zero (z −30)": [0, 0, -30, 0, 0, 0], "z +40": [0, 0, 40, 0, 0, 0],
    "x +35": [35, 0, 0, 0, 0, 0], "y −28": [0, -28, 0, 0, 0, 0], "y +60": [0, 60, 0, 0, 0, 0],
    "roll +20": [0, 0, 0, 20, 0, 0], "pitch +20": [0, 0, 0, 0, 20, 0], "yaw +40": [0, 0, 0, 0, 0, 40],
}
_refs: dict = {}
_cfg = {"seed": SEED}


def _on(d: dict) -> str:
    return "torque" if d["kind"] == "twist" else "push" if d["kind"] == "push" else "force"


def grid(d: dict) -> list:
    x, top, out = START[_on(d)], TOP[_on(d)], []
    while x <= top * (1 + 1e-9):
        out.append(round(x, 6))
        x *= STEP
    return out


def _thin(tr: np.ndarray) -> np.ndarray:
    """The trace kept: 1 ms to DENSE s, then every SPARSE s; t, deviation, cranks, peak load, force, torque."""
    t = tr[:, 0]
    keep = (t <= DENSE) | (np.round(t / SPARSE, 6) % 1 < 1e-6)
    cols = [0, *range(1, 13), 31, *range(25, 31)]
    out = tr[keep][:, cols].copy()
    out[:, 13] = tr[keep][:, 19:25].max(1)
    return out.astype(np.float32)


def _init(refs: dict, seed: int = SEED) -> None:
    _refs.update(refs)
    _cfg["seed"] = seed


def _reference(job):
    name, off, seed = job
    return name, S.reference(off, seed, HORIZON)


def ladder(job) -> dict:
    """One pose × direction: every rung, the margin (last pass), the first failure."""
    pname, off, dname, base = job
    ref, runs, traces = _refs[pname], [], {}

    def run(J) -> bool | None:
        try:
            r = S.tap(off, {**base, "size": J}, _cfg["seed"], ref)
        except Refused as e:
            runs.append({"J": J, "refused": str(e)})
            return None
        traces[f"{pname}|{dname}|{J:g}"] = _thin(r["trace"])
        runs.append({"J": J, **r["metrics"]})
        return r["metrics"]["survived"] is True
    ok = bad = None
    past = 0
    for J in grid(base):
        got = run(J)
        if got is None:
            break
        if got and bad is None:
            ok = J
        elif not got:
            bad = J if bad is None else bad
            past += 1
            if past > EXTRA:
                break
    if ok is not None and bad is not None:
        lo, hi = ok, bad
        for _ in range(BISECT):
            mid = round(float(np.sqrt(lo * hi)), 6)
            got = run(mid)
            if got is None:
                break
            lo, hi = (mid, hi) if got else (lo, mid)
        ok, bad = lo, hi
    first = next((r for r in runs if r["J"] == bad), None)
    return {"pose": pname, "off": off, "dir": dname, "on": _on(base), "margin": ok, "fails": bad,
            "why": None if first is None else why(first), "runs": sorted(runs, key=lambda r: r["J"]), "traces": traces}


def why(m: dict) -> str:
    return ("trip: " + m["fault"] if m.get("fault") else "left the motion space" if m.get("inSpace") is False
            else "did not settle" if m.get("settle") is None else "unknown (space check)" if m.get("survived") is None
            else "?")


def modal(job) -> dict:
    """One pose: the six small taps at each size, full traces."""
    pname, off = job
    out = {}
    for key, dname in MODAL:
        base = DIRS[dname]
        for k in MODAL_SIZES:
            J = (M if _on(base) == "torque" else F) * k
            r = S.tap(off, {**base, "size": J}, _cfg["seed"], _refs[pname])
            tr = r["trace"]
            out[f"{pname}|{key}|{k:g}"] = tr[tr[:, 0] <= MODAL_T].astype(np.float32)
            out[f"{pname}|{key}|{k:g}|metrics"] = r["metrics"]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("what", choices=("ladder", "modal"))
    ap.add_argument("--poses", type=Path, default=None, help="JSON {name: offset from home}, added to POSES")
    ap.add_argument("--only", default=None, help="pose names, comma-separated; @file: the --poses file's alone")
    ap.add_argument("--dirs", default=None, help="direction names (DIRS), comma-separated")
    ap.add_argument("--seed", type=int, default=SEED, help="the machine's draw (clocks, tick phases: host/live.py)")
    ap.add_argument("--shard", default=None, help="i/k: this run takes jobs i, i + k, … (0-based) of the sorted list")
    ap.add_argument("-j", type=count, default=None)
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    a = ap.parse_args()
    filed = json.loads(a.poses.read_text()) if a.poses else {}
    given = {**POSES, **filed}
    if a.only == "@file":
        given = filed
    elif a.only:
        given = {k: given[k] for k in a.only.split(",")}
    own = {k: v.get("dirs", {}) for k, v in given.items() if isinstance(v, dict)}
    poses = {k: (v["off"] if isinstance(v, dict) else v) for k, v in given.items()}
    dirs = a.dirs.split(",") if a.dirs else list(DIRS)
    lookup = {**DIRS, **PUSH}
    shard = (0, 1) if a.shard is None else tuple(int(x) for x in a.shard.split("/"))
    if a.what == "modal":
        poses = dict(list(poses.items())[shard[0]::shard[1]])
    n, w0 = a.j or workers(), time.perf_counter()
    with ProcessPoolExecutor(min(n, len(poses))) as ex:
        refs = dict(ex.map(_reference, [(k, v, a.seed) for k, v in poses.items()]))
    reached = {k: {"target": (v["target"] - v["home"]).round(4).tolist(), "at": (v["at"] - v["home"]).round(4).tolist()}
               for k, v in refs.items()}
    print(f"references: {len(refs)} in {time.perf_counter() - w0:.0f} s", flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(n, initializer=_init, initargs=(refs, a.seed)) as ex:
        if a.what == "modal":
            arrays, metrics = {}, {}
            for got in ex.map(modal, poses.items()):
                for k, v in got.items():
                    (metrics if k.endswith("|metrics") else arrays)[k] = v
            np.savez_compressed(a.out / "modal.npz", **arrays)
            (a.out / "modal.json").write_text(json.dumps({"poses": poses, "reached": reached, "metrics": metrics}, indent=1))
        else:
            jobs = [(p, poses[p], d, lookup[d]) for p in poses for d in dirs]
            jobs += [(p, poses[p], d, v) for p in own for d, v in own[p].items()]
            jobs.sort(key=lambda j: j[2] not in ("+x", "-x", "+y", "-y"))  # the long ones (side taps trip) first
            jobs = jobs[shard[0]::shard[1]]
            out, traces = [], {}
            for r in ex.map(ladder, jobs):
                traces.update(r.pop("traces"))
                out.append(r)
                print(f"{r['pose']:14} {r['dir']:9} margin {r['margin']} fails {r['fails']}: {r['why']}", flush=True)
            np.savez_compressed(a.out / "traces.npz", **traces)
            (a.out / "ladders.json").write_text(json.dumps({"seed": a.seed, "shard": a.shard, "poses": poses, "reached": reached,
                                                            "ladders": out, "wall_s": time.perf_counter() - w0}, indent=1))
    print(f"-> {a.out} ({time.perf_counter() - w0:.0f} s)")


if __name__ == "__main__":
    main()
