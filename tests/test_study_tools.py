"""design.study's process pool (design/studypool.py) and design.threshold's
search, without the meshes: a worker that dies loses only its design; a
synthetic study (valid iff β ≥ a threshold per r) gives threshold.mjs's
table."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from design import studypool, threshold
from design.cli import OUT


def _init(fail):
    if fail:
        raise RuntimeError("no assets")


def _run(design):
    if design.get("crash"):
        os._exit(3)  # a segfault's stand-in: the process is gone, no exception
    return {"design": design, "ok": True}


def test_a_dead_worker_loses_only_its_design():
    got = []
    queue = [{"n": k, **({"crash": True} if k == 3 else {})} for k in range(8)]
    studypool.run_pool(queue, 2, _init, _run, (False,), got.append)
    assert sorted(x["design"]["n"] for x in got) == list(range(8))
    lost = [x for x in got if "error" in x]
    assert [x["design"]["n"] for x in lost] == [3] and "worker died" in lost[0]["error"]


def test_workers_that_cannot_start_leave_every_design_not_run():
    got = []
    studypool.run_pool([{"n": 0}, {"n": 1}], 2, _init, _run, (True,), got.append)
    assert len(got) == 2 and all(x["error"].startswith("not run: every worker died") for x in got)
    assert "no assets" in got[0]["error"]


TRUE = {110: 9.3, 120: 8.15}  # the synthetic collision-free threshold per r


def _fake_study(cmd, **kw):
    """python -m design.study --designs f --out o …: valid iff β ≥ TRUE[r]."""
    a = dict(zip(cmd[3::2], cmd[4::2]))
    designs = json.loads(Path(a["--designs"]).read_text())
    with open(OUT / f"{a['--out']}.jsonl", "w") as fh:
        for d in [{"r": 117.5, "beta": 8.9, "e": 5, "baseline": True}, *designs]:
            fh.write(json.dumps({"design": d, "home": {"violation": None}, "rays": [], "valid": d["beta"] >= TRUE[d["r"]]}
                                if not d.get("baseline") else {"design": d, "valid": True}) + "\n")
    return subprocess.CompletedProcess(cmd, 0)


def test_threshold_bisects_to_the_resolution(monkeypatch):
    name = f"test_threshold_{os.getpid()}"
    OUT.mkdir(parents=True, exist_ok=True)  # gitignored: a clean checkout (the cloud box) has none
    home = OUT / f"{name}_home.jsonl"
    rows = [{"design": {"r": r, "beta": b, "e": 5}, "home": {"violation": None if b >= 7 else {"type": "collision"}}}
            for r in (110, 120) for b in (5, 6, 7)]
    home.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    monkeypatch.setattr(threshold.subprocess, "run", _fake_study)
    try:
        threshold.main([home.name, "--r", "110,120", "--res", "0.5", "--out", name])
        table = json.loads((OUT / f"{name}.json").read_text())
    finally:
        for f in OUT.glob(f"{name}*"):
            f.unlink()
    # the smallest probed β known valid, within res of the true threshold
    assert [(t["r"], t["beta"]) for t in table] == [(110, 9.5), (120, 8.5)]
    for t in table:
        assert TRUE[t["r"]] <= t["beta"] < TRUE[t["r"]] + 0.5 + 1e-9


def test_threshold_refuses_rewriting_its_reuse():
    with pytest.raises(ValueError, match="rewritten by this run"):
        threshold.args(["h.json", "--out", "x", "--reuse", "X.jsonl"])
