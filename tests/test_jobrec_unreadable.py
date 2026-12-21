"""tools/jobrec.py: a record file that does not parse (or is not an object) is an error row in `stages.py jobs`, never
silently omitted: the run it records exists, and hiding it reads as "that run never happened"."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


jobrec = _load("jobrec")


@pytest.fixture()
def jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    d = jobrec.jobs_dir()
    d.mkdir(parents=True)
    good = {
        "id": "probe-abc123-1",
        "name": "probe",
        "sha": "abc123def456",
        "cwd": str(tmp_path),
        "status": str(tmp_path / "status.json"),
        "state": "done",
        "stages": [],
        "started": 10.0,
        "pid": None,
    }
    (d / "probe-abc123-1.json").write_text(json.dumps(good))
    (d / "broken.json").write_text("{")
    (d / "alist.json").write_text("[1, 2]")
    return d


def test_load_all_surfaces_an_unreadable_record_as_an_error_row(jobs):
    recs = jobrec.load_all()
    by_id = {r["id"]: r for r in recs}
    assert by_id["probe-abc123-1"]["state"] == "done"
    for rid in ("broken", "alist"):
        assert by_id[rid]["state"] == "unreadable", by_id[rid]
        assert by_id[rid].get("note"), by_id[rid]


def test_the_jobs_table_shows_the_unreadable_record_instead_of_dropping_it(jobs, capsys):
    assert jobrec.table(as_json=False, limit=20) == 0
    out = capsys.readouterr().out
    assert "broken.json" in out and "unreadable" in out and "probe" in out
    assert jobrec.table(as_json=True, limit=20) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["state"] for r in rows].count("unreadable") == 2


def test_resume_leaves_an_unreadable_record_alone_and_says_so(jobs, monkeypatch, capsys):
    monkeypatch.setattr(jobrec, "boot_time", lambda: "boot")
    assert jobrec.resume({}, dry=True) == 0
    err = capsys.readouterr().err
    assert "broken" in err and "unreadable" in err
