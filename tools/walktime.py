"""Time a routine's certification walk (host/safety/admission.py script, the call host/served/certjobs.py Walks makes) outside the hub.

    sh tools/run.sh -m 1 5 uv run python tools/walktime.py <params file> [--procs N] [--reps R]

<params file>: a sweep generator's params (host/routines/generators/sweep.py), compiled at amp 1 about home. --procs: the walk pool's children
(0: the caller walks, as before the pool; default SP2_WALK_PROCS, else space/walkrun.py procs()). Prints one JSON line: the import and space
build, the pool's build (the first long walk pays it once per worker), each rep's walk in seconds, the walk's CPU seconds (the cost whatever else runs; wall at idle ~ cpu / procs), the machine's load, and the verdict. The
timing run's rules: a quiet machine, the same load for the runs compared (state it), reps after the first are warm."""

from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np
import psutil

from host.base.rate import HOST_HZ
from host.routines import compile as routine_compile
from host.safety import admission
from host.safety.guard import Safety
from space.scene import home_pose
from space.walkrun import WalkPool, procs, settle


def cpu_s() -> float:
    """CPU seconds (user + system) of this process and its children so far: the walk's cost whatever else the machine runs."""
    me = psutil.Process()
    return sum(p.cpu_times().user + p.cpu_times().system for p in [me, *me.children(recursive=True)])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("params")
    ap.add_argument("--procs", type=int, default=None)
    ap.add_argument("--reps", type=int, default=2)
    args = ap.parse_args()
    t0 = time.perf_counter()
    safety = Safety(walks=True)
    table = routine_compile.compile_routine("sweep", json.load(open(args.params)))
    home, script = np.asarray(home_pose(), float), table.routine.script()
    t1 = time.perf_counter()
    pool = WalkPool(safety.srv.signature, procs() if args.procs is None else args.procs)
    if pool.usable:
        settle(pool)
    t2 = time.perf_counter()
    walks, cpus, check = [], [], {}
    for _ in range(args.reps):
        c0, t = cpu_s(), time.perf_counter()
        check = admission.script(safety.mover, script, home, HOST_HZ, {}, lambda: False, None, pool)
        walks.append(round(time.perf_counter() - t, 2))
        cpus.append(round(cpu_s() - c0, 2))
    pool.close()
    print(
        json.dumps(
            {
                "samples": int(table.routine.n),
                "procs": pool.n,
                "load": [round(x, 1) for x in os.getloadavg()],
                "import_space_s": round(t1 - t0, 1),
                "pool_build_s": round(t2 - t1, 1),
                "walk_s": walks,
                "cpu_s": cpus,
                "bad": check["bad"] is not None,
                "k": check["k"],
            }
        )
    )


if __name__ == "__main__":
    main()
