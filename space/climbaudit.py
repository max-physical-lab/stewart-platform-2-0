"""ranges' coarse-to-fine walk audited (uv run python -m space.climbaudit
[--workers N] [--n N] [--poses N]): the samples climb (space/project.py)
certified with balls larger than e (they are also the covers' of space/walkcover.py: a routine's ticks, certified with the 4e and
2e balls) — the error ball's bounds (space/error.py,
space/nbfall.py: FORM) were fitted at e — each sampled by the oracle
(space/oracle.py) over its own ball, e·2^k. Poses: home, the disconnected
slice's, and random ones the fast wall takes around home. Writes
<state>/climbaudit.json: per level, the balls sampled and every failure.
Sampled, not proven (as the oracle).
"""

from __future__ import annotations

import json
import sys
import time
from typing import TYPE_CHECKING

import numpy as np

from core import procpool
from core import paths
from .project import ladder, ranges
from .scene import home_pose
from .space import FAST, run

if TYPE_CHECKING:
    from .oracle import Oracle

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
    from .tracked_platform import Platform

    pose, (qs, last), k, n = job
    assert _oracle is not None
    P = Platform(_oracle.C.rig)
    P.restore((np.array(qs), np.array(last)))
    from .error import ERR

    _oracle.err = {"e": ERR["e"] * 2**k, "rho": ERR["rho"]}
    fail, worst, m = _oracle.at(P, n)
    return pose, k, fail, worst, m


def main(workers: int, n: int, count: int) -> int:
    """The ladder's rungs (2e, 4e: space/walkcover.py's covers, space/project.py's ranges) audited -> how many sampled balls failed."""
    from space.runtime import server

    sp = server().space
    home = home_pose()
    rng, P, poses = (
        np.random.default_rng(0),
        sp.platform(),
        [home, np.array([-14.374, 24.0, 32.029, -8.661, -0.418, -9.306])],
    )
    while len(poses) < count:
        x = home + rng.uniform(-1, 1, 6) * SPREAD
        P.reset()
        if not sp.check(P, x, FAST)["stop"]:
            poses.append(x)
    t0 = time.perf_counter()
    jobs = [(*p, n) for p in passes(sp, poses)]
    print(f"{len(jobs)} balls above e at {len(poses)} poses ({time.perf_counter() - t0:.0f} s)", flush=True)
    levels = {}
    with procpool.pool(workers, initializer=_init) as pool:
        for m, (pose, k, fail, worst, samples) in enumerate(pool.map(_audit, jobs)):
            lv = levels.setdefault(k, {"balls": 0, "samples": 0, "least": np.inf, "failures": []})
            lv["balls"], lv["samples"], lv["least"] = lv["balls"] + 1, lv["samples"] + samples, min(lv["least"], worst)
            if fail:
                lv["failures"].append({"pose": pose, "what": fail})
                print(f"  level {k} {np.round(pose, 3).tolist()}: {fail}", flush=True)
            if m % 50 == 0:
                print(f"  {m}/{len(jobs)} ({time.perf_counter() - t0:.0f} s)", flush=True)
    out_file = paths.out_dir("climbaudit.json")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps({"n": n, "poses": len(poses), "levels": levels}, indent=1))
    for k, lv in sorted(levels.items()):
        print(
            f"level {k} (e·{2**k}): {lv['balls']} balls, {lv['samples']} samples, least clearance {lv['least']:.3f} mm, {len(lv['failures'])} failures"
        )
    return sum(len(lv["failures"]) for lv in levels.values())


if __name__ == "__main__":
    a = sys.argv[1:]
    opt = lambda f, d: int(a[a.index(f) + 1]) if f in a else d
    from .cores import workers

    sys.exit(1 if main(opt("--workers", workers()), opt("--n", 200), opt("--poses", 6)) else 0)
