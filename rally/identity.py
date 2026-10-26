"""A rally's identity proof for a change that must not move a result (a speed-up, a refactor): `rally.identity` runs
rallies as rally/bench.py draws them (the same seeds, the machine's errors on) with the whole trajectory recorded
(rally/trial.py `record`: the pose, the setpoint, the crank angles, the ball and its quaternion every 5 ms) and
prints, per seed, a sha256 of those bytes (`traj`), of the trial's result with its wall-clock fields left out (`out`:
the per-hit drive stats, the gate's verdicts, the learners' state) and of the per-hit drives alone (`drv`). Run it on
two refs and compare the files with `--diff A.json B.json`.

Deterministic planners only: "tick" and "proc" (bit for bit the tick's); "model" applies a plan after its wall-clock
round trip, so two runs of it differ by themselves (catching/offtick.py).

    sh tools/lane.sh -m 1.2 4 uv run python -m rally.identity --planner tick -n 24 --max-hits 60 -j 4 -o design/out/rally/id_a.json
    uv run python -m rally.identity --diff design/out/rally/id_a.json design/out/rally/id_b.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

WALL_CLOCK = {"plan_ms", "step_us_max", "step_us_p99", "step_max_at", "rtt_ms_max", "plans_lost", "late", "stale", "busy"}
DRIVE = ("violated", "follow_err_deg", "sat_ms", "over23_ms", "rpm_max", "load_max", "where", "err_at")


def _json(o):
    return o.tolist() if hasattr(o, "tolist") else float(o)


def _sha(o) -> str:
    return hashlib.sha256(json.dumps(o, default=_json, sort_keys=True).encode()).hexdigest()


def digest(seed: int, planner: str, max_hits: int, setup: tuple = (), hold: float = 0.0) -> dict:
    """One rally of rally/bench.py's seed `seed` (its draw; `setup`: D, H, AZ, else bench's), recorded: the hashes (module
    doc) and the CPU s it took."""
    from balance.wall import Wall
    from host.rallier import RSPEC

    from . import draw
    from .bench import AZ, D, H
    from .orbit import Setup
    from .trial import run

    d, h, az = setup or (D, H, AZ)
    wall = Wall(distance=d, azimuth=az)
    truth, cam, level, tw, serve = draw.ball_camera(seed, {}, wall)
    tw, world = draw.machine(seed, {}, tw, True)
    cam, tw, world = draw.over(seed, {}, cam, tw, world, wall)
    c0 = time.process_time()
    m, traj = run(Setup(wall, h), truth=truth, wall=tw, camera=cam, spec=RSPEC, seed=seed, level=level, serve_xy=serve,
                  max_hits=max_hits, planner=planner, gate=True, world=world, record=True, hold=hold)
    cpu = time.process_time() - c0
    assert traj is not None
    h = hashlib.sha256()
    for c in sorted(traj):
        h.update(traj[c].tobytes())
    return {"seed": seed, "traj": h.hexdigest(), "out": _sha({k: v for k, v in m.items() if k not in WALL_CLOCK}),
            "drv": _sha([[x["drive"].get(k) for k in DRIVE] for x in m["per_hit"]]), "hits": m["hits"], "end": m["end"],
            "t": m["t"], "violations": m["violations"], "limit": m["limit"], "load_max": m["load_max"], "cpu_s": cpu}


def _job(a: tuple) -> dict:
    return digest(*a)


def diff(a: str, b: str) -> int:
    """Seeds whose hashes differ between two files (0: identical)."""
    ra, rb = ({r["seed"]: r for r in json.load(open(f))} for f in (a, b))
    bad = [s for s in sorted(ra.keys() | rb.keys()) if s not in ra or s not in rb
           or any(ra[s][k] != rb[s][k] for k in ("traj", "out", "drv", "hits", "end", "violations", "limit"))]
    ca, cb = (sum(r["cpu_s"] for r in x.values()) for x in (ra, rb))
    ts = sum(r["t"] for r in ra.values())
    print(f"{len(ra)} vs {len(rb)} rallies, {len(bad)} differ{': ' + str(bad) if bad else ''}; "
          f"sim {ts:.0f} s, CPU {ca:.0f} s -> {cb:.0f} s (sim/CPU {ts / ca:.2f} -> {ts / cb:.2f})")
    return len(bad)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--planner", default="tick", choices=("tick", "proc"))
    ap.add_argument("-n", type=int, default=24)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--max-hits", type=int, default=60)
    ap.add_argument("--setup", type=float, nargs=3, metavar=("D", "H", "AZ"), default=())
    ap.add_argument("--hold", type=float, default=0.0)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o")
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"))
    a = ap.parse_args()
    if a.diff:
        sys.exit(1 if diff(*a.diff) else 0)
    jobs = [(a.seed0 + i, a.planner, a.max_hits, tuple(a.setup), a.hold) for i in range(a.n)]
    rows = []
    with ProcessPoolExecutor(a.j, mp.get_context("spawn")) as ex:
        for r in ex.map(_job, jobs, chunksize=1):
            rows.append(r)
            print(f"seed {r['seed']}: {r['hits']} hits, {r['end']}, traj {r['traj'][:12]} out {r['out'][:12]} "
                  f"drv {r['drv'][:12]} ({r['cpu_s']:.0f} CPU s)", flush=True)
    if a.o:
        Path(a.o).parent.mkdir(parents=True, exist_ok=True)
        json.dump(rows, open(a.o, "w"), indent=1)
        print(f"-> {a.o}")


if __name__ == "__main__":
    main()
