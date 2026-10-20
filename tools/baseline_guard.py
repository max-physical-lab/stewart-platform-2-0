"""lint's baseline guard: .basedpyright/baseline.json stays empty. It was the list of type errors that existed when
basedpyright came (1304); all were fixed, so an entry now is a hit someone recorded instead of fixing."""

import json
import sys

n = sum(len(v) for v in json.load(open(".basedpyright/baseline.json"))["files"].values())
if n:
    sys.exit(f"lint: the baseline has {n} entries: fix the type error, do not record it (it is empty by rule)")
print("lint: baseline empty", file=sys.stderr)
