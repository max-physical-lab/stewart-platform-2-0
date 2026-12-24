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


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("results")
    ap.add_argument("set")
    ap.add_argument("--parts", required=True)
    ap.add_argument("--per", type=int, default=8)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    doc = json.loads(Path(a.results).read_text())
    spec, moves = dict(doc["sets"][a.set]), doc["results"][a.set]["moves"]
    spec.pop("keep", None)
    v, per = spec.pop("v", {}), spec.pop("per", a.per)
    spec.pop("total", None)
    before = {m["i"] for m in moves if m["contact"]}
    seeds = sorted({m["seed"] for m in moves if m["contact"]})
    parts = json.loads(a.parts)
    flat = [(name, {"v": {**v, **p}, "seed": s, "first": s * per, "n": per, **spec}) for name, p in parts.items() for s in seeds]
    got: dict[str, list] = {name: [] for name in parts}
    with procpool.pool(a.j) as ex:
        for (name, _), res in zip(flat, ex.map(B.chain, [j for _, j in flat]), strict=True):
            got[name] += res["moves"]
    out = {"set": a.set, "contacts_before": len(before), "moves_in_runs": len(seeds) * per, "parts": {}}
    for name, ms in got.items():
        now = {m["i"] for m in ms if m["contact"]}
        out["parts"][name] = {"still": len(before & now), "new": len(now - before), "still_i": sorted(before & now), "new_i": sorted(now - before), "moves": ms}
        print(f"{a.set}: {name}: {len(before & now)} of {len(before)} still touch, {len(now - before)} new in {len(seeds) * per} moves", flush=True)
    Path(a.o).write_text(json.dumps(out))


if __name__ == "__main__":
    os.environ.setdefault("SP2_NO_JOBDESK", "cloud session: no jobdesk available")
    main()
