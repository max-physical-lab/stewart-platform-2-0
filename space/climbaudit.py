"""ranges' coarse-to-fine walk audited (uv run python -m space.climbaudit
[--workers N] [--n N] [--poses N]): the samples climb (space/project.py)
certified with balls larger than e — the error ball's bounds (space/error.py,
space/nbfall.py: FORM) were fitted at e — each sampled by the oracle
(space/oracle.py) over its own ball, e·2^k. Poses: home, the disconnected
slice's, and random ones the fast wall takes around home. Writes
design/out/climbaudit.json: per level, the balls sampled and every failure.
Sampled, not proven (as the oracle).
"""

from __future__ import annotations

import json
import multiprocessing as mp
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from .project import ladder, ranges
from .scene import ASSETS
from .space import FAST, run

if TYPE_CHECKING:
    from .oracle import Oracle

OUT = Path(__file__).resolve().parent.parent / "design" / "out" / "climbaudit.json"
SPREAD = np.array([30, 30, 20, 10, 10, 15], float)  # mm, deg: random poses around home
_oracle: Oracle | None = None


def passes(sp, poses) -> list:
    """(pose, P's state, level) of every sample climb certified at a level ≥ 1."""
    out, P = [], sp.platform()
    for k, s in enumerate(ladder(sp)[1:], 1):
        def rec(P_, pose, meshes=True, _check=type(s).check, _s=s, _k=k):  # noqa: B008 (bound per rung on purpose)
            c = _check(_s, P_, pose, meshes)
            if not c["stop"]:
                out.append((np.asarray(pose, float).tolist(), [x.tolist() for x in P_.save()], _k))
            return c
        s.check = rec
    try:
        for x in poses:
            run(ranges(sp, P, x))
    finally:
        for s in ladder(sp)[1:]:
            del s.check
    return out


def _init():
    global _oracle
    from .oracle import Oracle
    _oracle = Oracle()


def _audit(job):
    from .platform import Platform
    pose, (qs, last), k, n = job
    assert _oracle is not None
    P = Platform(_oracle.C.rig)
    P.restore((np.array(qs), np.array(last)))
    from .error import ERR
    _oracle.err = {"e": ERR["e"] * 2 ** k, "rho": ERR["rho"]}
    fail, worst, m = _oracle.at(P, n)
    return pose, k, fail, worst, m


def main(workers: int, n: int, count: int) -> None:
    from twin.space import server
    sp = server().space
    home = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    rng, P, poses = np.random.default_rng(0), sp.platform(), [home, np.array([-14.374, 24.0, 32.029, -8.661, -0.418, -9.306])]
    while len(poses) < count:
        x = home + rng.uniform(-1, 1, 6) * SPREAD
        P.reset()
        if not sp.check(P, x, FAST)["stop"]:
            poses.append(x)
    t0 = time.perf_counter()
    jobs = [(*p, n) for p in passes(sp, poses)]
    print(f"{len(jobs)} balls above e at {len(poses)} poses ({time.perf_counter() - t0:.0f} s)", flush=True)
    levels = {}
    with ProcessPoolExecutor(workers, mp.get_context("spawn"), initializer=_init) as pool:
        for m, (pose, k, fail, worst, samples) in enumerate(pool.map(_audit, jobs)):
            lv = levels.setdefault(k, {"balls": 0, "samples": 0, "least": np.inf, "failures": []})
            lv["balls"], lv["samples"], lv["least"] = lv["balls"] + 1, lv["samples"] + samples, min(lv["least"], worst)
            if fail:
                lv["failures"].append({"pose": pose, "what": fail})
                print(f"  level {k} {np.round(pose, 3).tolist()}: {fail}", flush=True)
            if m % 50 == 0:
                print(f"  {m}/{len(jobs)} ({time.perf_counter() - t0:.0f} s)", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"n": n, "poses": len(poses), "levels": levels}, indent=1))
    for k, lv in sorted(levels.items()):
        print(f"level {k} (e·{2 ** k}): {lv['balls']} balls, {lv['samples']} samples, least clearance "
              f"{lv['least']:.3f} mm, {len(lv['failures'])} failures")


if __name__ == "__main__":
    a = sys.argv[1:]
    opt = lambda f, d: int(a[a.index(f) + 1]) if f in a else d  # noqa: E731
    from .cores import workers
    main(opt("--workers", workers()), opt("--n", 200), opt("--poses", 6))
