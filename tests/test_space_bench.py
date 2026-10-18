"""space/bench.py runs its workloads and writes their costs (a smoke run: a
few items, --quick)."""

import json

from space.bench import main


def test_the_bench_runs(tmp_path):
    out = tmp_path / "bench.json"
    main(["--quick", "--only", "a2,b,b2", "--out", str(out)])
    doc = json.loads(out.read_text())
    rows = {r["name"]: r for r in doc["rows"]}
    assert set(rows) == {"a2", "b", "b2"}
    assert all(r["ms"] > 0 and r["cpuMs"] > 0 for r in rows.values())
    assert {"warmMs", "ms"} <= set(doc["setup"])
