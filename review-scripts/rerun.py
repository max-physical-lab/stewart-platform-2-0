"""The runs of a kept set that touched the edge, again, with one part changed: for every changed part, how many of the same moves still touch, and
how many of the runs' other moves do now.

    uv run python review-scripts/rerun.py RESULTS.json SET --parts '{"way none": {"way": "none"}, ...}' -j 4 -o out.json"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import rvbench as B
from core import procpool


def chain(job: dict) -> dict:
    """`rvbench.chain`; a part the machine cannot run (a cone it cannot hold) is an answer, not the end of the others."""
    try:
        return B.chain(job)
    except Exception as e:  # noqa: BLE001
        return {"moves": [], "error": f"{type(e).__name__}: {e}"}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("results")
    ap.add_argument("set")
    ap.add_argument("--parts", required=True)
    ap.add_argument("--per", type=int, default=8)
    ap.add_argument("--runs", type=int, default=99, help="the first so many of the runs that touched")
    ap.add_argument("--skip", type=int, default=0, help="without the first so many of them")
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    doc = json.loads(Path(a.results).read_text())
    spec, moves = dict(doc["sets"][a.set]), B.fair_starts(doc["results"][a.set]["moves"])
    spec.pop("keep", None)
    v, per = spec.pop("v", {}), spec.pop("per", a.per)
    spec.pop("total", None)
    before = {m["i"] for m in moves if m["contact"]}
    seeds = sorted({m["seed"] for m in moves if m["contact"]})[a.skip : a.skip + a.runs]
    before = {m["i"] for m in moves if m["contact"] and m["seed"] in seeds}
    last = {s: max(m["i"] for m in moves if m["contact"] and m["seed"] == s) - s * per + 1 for s in seeds}  # moves a run is needed for
    parts = json.loads(Path(a.parts[1:]).read_text() if a.parts.startswith("@") else a.parts)
    flat = [(name, {"v": {**v, **p}, "seed": s, "first": s * per, "n": last[s], **spec}) for name, p in parts.items() for s in seeds]
    got: dict[str, list] = {name: [] for name in parts}
    with procpool.pool(a.j) as ex:
        for (name, _), res in zip(flat, ex.map(chain, [j for _, j in flat]), strict=True):
            got[name] += res["moves"]
            if "error" in res:
                print(f"{name}: {res['error']}", flush=True)
    out = {"set": a.set, "contacts_before": len(before), "moves_in_runs": sum(last.values()), "parts": {}}
    for name, ms in got.items():
        now = {m["i"] for m in B.fair_starts(ms) if m["contact"]}
        out["parts"][name] = {"still": len(before & now), "new": len(now - before), "still_i": sorted(before & now), "new_i": sorted(now - before), "moves": ms}
        print(f"{a.set}: {name}: {len(before & now)} of {len(before)} still touch, {len(now - before)} new in {sum(last.values())} moves", flush=True)
    Path(a.o).write_text(json.dumps(out))


if __name__ == "__main__":
    os.environ.setdefault("SP2_NO_JOBDESK", "cloud session: no jobdesk available")
    main()
