"""Time a routine's certification walk (host/safety/admission.py script, the call host/served/certjobs.py Walks makes) outside the hub.

    sh tools/run.sh -m 1 5 uv run python tools/walktime.py <params file>: a sweep generator's params (host/routines/generators/sweep.py), compiled at amp 1 about home. --threads: the batched walk's
threads (0: `check` pose by pose, the definition; default SP2_WALK_THREADS, else the idle cores: space/walkbatch.py threads()). Prints one
JSON line: the import and space build, each rep's walk in seconds, its CPU seconds (the cost whatever else runs; wall at idle ~ cpu / threads),
the cover's tally (ticks, per ladder level the ticks covered and the checkpoints asked, ticks asked alone), the machine's load, and the verdict. The timing run's rules: a quiet machine, the same load for the runs compared (state it), reps after the
first are warm (the first loads the kernels from the cache)."""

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
from space import walkbatch, walkcover


def cpu_s() -> float:
    """CPU seconds (user + system) of this process so far: the walk's cost whatever else the machine runs."""
    t = psutil.Process().cpu_times()
    return t.user + t.system


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("params")
    ap.add_argument("--threads", type=int, default=None)
    ap.add_argument("--reps", type=int, default=2)
    args = ap.parse_args()
    t0 = time.perf_counter()
    safety = Safety(walks=True)
    table = routine_compile.compile_routine("sweep", json.load(open(args.params)))
    home, script = np.asarray(home_pose(), float), table.routine.script()
    t1 = time.perf_counter()
    if args.threads == 0:
        walkbatch.MIN_POSES = 1 << 60  # every walk pose by pose
    elif args.threads is not None:
        os.environ["SP2_WALK_THREADS"] = str(args.threads)
    walks, cpus, check = [], [], {}
    for _ in range(args.reps):
        c0, t = cpu_s(), time.perf_counter()
        check = admission.script(safety.mover, script, home, HOST_HZ, {}, lambda: False, None)
        walks.append(round(time.perf_counter() - t, 2))
        cpus.append(round(cpu_s() - c0, 2))
    print(
        json.dumps(
            {
                "samples": int(table.routine.n),
                "threads": 0 if args.threads == 0 else walkbatch.threads(),
                "load": [round(x, 1) for x in os.getloadavg()],
                "import_space_s": round(t1 - t0, 1),
                "walk_s": walks,
                "cover": walkcover.last,
                "cpu_s": cpus,
                "bad": check["bad"] is not None,
                "k": check["k"],
            }
        )
    )


if __name__ == "__main__":
    main()
