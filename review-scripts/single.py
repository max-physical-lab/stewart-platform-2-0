"""Single moves of a set, each in a run of its own, with one part changed at a time.

    uv run python review-scripts/single.py --moves 63,67 --shove 150 --parts '{"as it is": {}, "no way": {"way": "none"}}' [-j 4] -o out.json"""

import argparse
import json
import os
from pathlib import Path

import rvbench as B

if __name__ == "__main__":
    os.environ.setdefault("SP2_NO_JOBDESK", "cloud session: no jobdesk available")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--moves", required=True)
    ap.add_argument("--shove", type=float, default=150)
    ap.add_argument("--parts", required=True)
    ap.add_argument("--per", type=int, default=8)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    parts = json.loads(Path(a.parts[1:]).read_text() if a.parts.startswith("@") else a.parts)
    ids = [int(x) for x in a.moves.split(",")]
    got = B.sweep({n: [{"v": v, "seed": i // a.per, "first": i, "n": 1, "shove": a.shove, "every": 4.5} for i in ids] for n, v in parts.items()}, a.j)
    for n, r in got.items():
        print(f"{n}: {sum(m['contact'] for m in r['moves'])} of {len(ids)} touch;", " ".join(f"{m['i']}:{m['max_r']:.0f}{'*' if m['contact'] else ''}" for m in r["moves"]), flush=True)
    Path(a.o).write_text(json.dumps(got))
