"""space/bench.py runs both sides on the same inputs and they agree where the
definitions are one (a smoke run: a few items, --quick)."""

import json

from space.bench import main


def test_the_bench_runs_both_sides_alike(tmp_path):
    out = tmp_path / "bench.json"
    main(["--js", "--quick", "--only", "a2,b,b2", "--out", str(out)])
    doc = json.loads(out.read_text())
    rows = {r["name"]: r for r in doc["rows"]}
    assert set(rows) == {"a2", "b", "b2"}
    for r in rows.values():
        assert r["agree"], r
        assert r["py"]["ms"] > 0 and r["js"]["ms"] > 0 and r["wall"] > 0
    assert {"warmMs", "ms"} <= set(doc["setup"]["py"]) and {"warmMs", "ms"} <= set(doc["setup"]["js"])
