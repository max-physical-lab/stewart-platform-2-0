"""The ball pushed and called back on the full simulator, the plate 40 ms late: the filter's bias as it was (`now`) against bounded (`bound`), on the same seeds.

    PYTHONPATH=.:review-scripts/push uv run python review-scripts/push/pushsim.py --part 0 --of 4 -j 4 -o pushsim.0.json
    PYTHONPATH=.:review-scripts/push uv run python review-scripts/push/tab.py pushsim.*.json

20 seeds of each: a ball at rest pushed for 0.1 s to 50, 100, 150 and 200 mm/s (H50 ... H200: levels H1-H4), and a move 40, 60 or 80 mm out,
called back after 1.2 s, with no push (M0: level G3). A part holds every fourth seed for both versions, so it is a paired comparison by itself.
One run takes about 15 s of one core and 0.9 GB is enough for one worker. The seed draws the base's lean, the camera and the direction."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import pf

VERSIONS = {"now": {"bias_max": 1e9}, "bound": {}}


def jobs(part: int, of: int) -> list[dict]:
    """The runs of one part, in the order they are made."""
    out = []
    for name, kf in VERSIONS.items():
        for seed in range(part, 20, of):
            base = dict(name=name, kf=kf, late=0.04, seed=seed)
            out += [dict(base, tag=f"H{dv}", case="H", dv=float(dv)) for dv in (50, 100, 150, 200)]
            out.append(dict(base, tag="M0", case="M", dv=0.0))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--of", type=int, default=4)
    ap.add_argument("-j", type=int, default=4, help="workers")
    ap.add_argument("-n", type=int, help="only the first n runs (a trial of the setup)")
    ap.add_argument("-o", required=True, help="the runs, one JSON list")
    a = ap.parse_args()
    todo, rows = jobs(a.part, a.of)[: a.n], []
    with ProcessPoolExecutor(a.j, mp_context=get_context("spawn")) as ex:
        for r in ex.map(pf.run, todo):
            rows.append(r)
            print(len(rows), "of", len(todo), r["name"], r["tag"], "seed", r["seed"], r.get("error", f"far {r.get('far')} mm, contact {r.get('contact')}"), flush=True)
    failed = [r for r in rows if "error" in r]
    Path(a.o).write_text(json.dumps([r for r in rows if "error" not in r]))
    print(len(rows), "runs,", len(failed), "errors ->", a.o)
    raise SystemExit(1 if failed else 0)
