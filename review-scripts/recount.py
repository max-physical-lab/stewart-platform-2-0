"""The summary of kept results again (rvbench.summary: without the moves that began in the loss before them).

    uv run python review-scripts/recount.py RESULTS.json [...]"""

import json
import sys

import rvbench as B

for f in sys.argv[1:]:
    doc = json.load(open(f))
    for name, r in doc.get("results", {}).items():
        s = B.summary(r["moves"])
        print(f.rsplit("/", 1)[-1], name, json.dumps({k: s[k] for k in s if k not in ("max_r_p50_p90_max", "end_r_p50_p90_max")}))
