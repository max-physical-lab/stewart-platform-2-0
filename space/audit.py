"""Every claim of a motion_space JSON put to the oracle (space/oracle.py: the
real error ball sampled, the IK and the full exact check at each sample).

    uv run python -m space.audit [motion_space JSON] [tasks JSON] [--workers N] [--n 600] [--n-path 200] [--step 5]

With the tasks file (`npm run space` writes <state>/space_tasks.json):
every task's certified path, home's cone, each ball's balance cap. A doc
without one (an old one's, which kept no paths): its extents' poses, each
reached from zero on a straight line (through home where that leaves the
IK) and checked there only (the line is no claim), then home's cone and
the caps (their own walks from home, claimed all along; the way from zero
to home is not). A pose neither line reaches is listed n/a
(unchecked). Then the ladder's rungs the walk's covers use (2e, 4e: space/climbaudit.py), sampled at --ladder-poses poses.
Exit 1 if any claim fails.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from core import procpool
from . import climbaudit
from .oracle import N, N_PATH, STEP, Oracle, certified
from .cores import count, workers
from .pipeline import tasks_path
from .scene import ASSETS

AXES = ["x", "y", "z", "roll", "pitch", "yaw"]
_o: Oracle | None = None


def _init():
    global _o
    _o = Oracle()


def _one(label, paths, n, n_path, step, end, skip):
    assert _o is not None
    t0, why = time.perf_counter(), None
    for path in paths:  # the first that the IK walks (a pathless pose: straight, else through home; its end the claim)
        why, worst, m = _o.path(path, n=n_path, n_end=n, step=step, end=end, skip=skip)
        if not (why and why.endswith("the path leaves the IK")):
            break
    reached = not (
        end and why and why.endswith("the path leaves the IK")
    )  # a pathless pose no line here reaches: unchecked
    return label, why, worst, m, time.perf_counter() - t0, reached


def claims(doc: dict, tasks: dict | None) -> list:
    """(label, [paths to try], only the end claimed, segments not claimed) per claim."""
    if tasks is not None:
        return [(lab, [p], False, 0) for lab, p in certified(doc, tasks)]
    z, home = np.zeros(6), np.array(doc["home"]["pose"], float)
    out = []
    for k, e in enumerate(doc["extents"]):
        for side in ("min", "max"):
            q = np.array(e["at"][side], float)
            out.append((f"{AXES[k]} {side} {e[side]} (by {e['by'][side]})", [[z, q], [z, home, q]], True, 0))
    return out + [
        (lab, [p], False, 1) for lab, p in certified(doc, {"tasks": []})
    ]  # from home on: zero → home unclaimed


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("doc", nargs="?", default=str(ASSETS / "motion_space.json"))
    ap.add_argument("tasks", nargs="?", default=None)
    ap.add_argument("--workers", type=count, default=None)
    ap.add_argument("--n", type=int, default=N)
    ap.add_argument("--n-path", type=int, default=N_PATH)
    ap.add_argument("--step", type=float, default=STEP)
    ap.add_argument(
        "--ladder-poses",
        type=int,
        default=6,
        help="poses whose 2e and 4e balls (space/climbaudit.py: the covers a routine's walk relies on) are sampled too; 0: skip",
    )
    a = ap.parse_args()
    doc = json.loads(Path(a.doc).read_text())
    tasks = (
        json.loads(Path(a.tasks).read_text())
        if a.tasks
        else json.loads(tasks_path().read_text())
        if a.doc == str(ASSETS / "motion_space.json") and tasks_path().exists()
        else None
    )
    if tasks is not None and tasks["signature"] != doc["signature"]:
        sys.exit(f"tasks {tasks['signature']} are not the doc's {doc['signature']}")
    jobs, t0, bad, total = claims(doc, tasks), time.perf_counter(), 0, 0
    print(
        f"{a.doc} ({doc['signature']}): {len(jobs)} claims, {a.n} samples per family at a claim's end, {a.n_path} along its path every {a.step} mm/deg",
        flush=True,
    )
    a.workers = a.workers or workers()  # space/cores.py
    with procpool.pool(a.workers, initializer=_init) as pool:
        futs = [pool.submit(_one, lab, paths, a.n, a.n_path, a.step, end, skip) for lab, paths, end, skip in jobs]
        for f in futs:
            lab, why, worst, m, s, reached = f.result()
            bad, total = bad + bool(why and reached), total + m
            print(
                f"{('FAIL' if reached else 'n/a ') if why else 'ok  '} {lab:<40} {why or 'clean'} ({m} samples, least {worst:.3f} mm, {s:.0f} s)",
                flush=True,
            )
    print(
        f"{bad} of {len(jobs)} claims fail; {total} samples in {time.perf_counter() - t0:.0f} s ({a.workers} workers)"
    )
    if a.ladder_poses:  # the balls above e the covers rest on (space/walkcover.py): sampled like the rest
        bad += climbaudit.main(a.workers, a.n, a.ladder_poses)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
