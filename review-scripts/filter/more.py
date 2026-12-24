"""The balls most likely to need more than the bound, no push: 80 more pairs each."""
import json, sys
from pathlib import Path
import rv, steady
if __name__ == "__main__":
    js = steady.P("lean1.8 brk6 more", 80, 1.8, first=1000, truth=steady.R6) + steady.P("lean1.8 rand more", 80, 1.8, first=2000, truth=None)
    for j in js:
        if j["truth"] is None: j["truth"] = f"rand:{j['seed']}"
    rv.main(js, sys.argv[1], 4); rv.table(json.loads(Path(sys.argv[1]).read_text()))
