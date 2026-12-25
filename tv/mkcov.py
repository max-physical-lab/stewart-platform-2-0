"""Throw-away: mkcov.py ROUND SECONDS_PER_LINE [--files F...]: a coverage round over test files, balanced by their last times."""
import gzip, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
name, per, files = sys.argv[1], float(sys.argv[2]), sys.argv[3:]
sec = json.loads(Path(sys.argv[0]).with_name("seconds.json").read_text())
w = sorted(((sec.get(f, 10.0) * 1.3 + 6, f) for f in files), reverse=True)
n = max(1, round(sum(s for s, _ in w) / (per * 4)))
lines = [[0.0, []] for _ in range(n)]
for s, f in w:
    one = min(lines, key=lambda x: x[0])
    one[0] += s
    one[1].append({"file": f, "job": {"mode": "cov"}})
(ROOT / "tv/rounds").mkdir(exist_ok=True)
gzip.open(ROOT / f"tv/rounds/{name}.json.gz", "wt").write(json.dumps({"lines": [x[1] for x in lines]}))
print(n, "lines", [round(x[0]) for x in lines])
