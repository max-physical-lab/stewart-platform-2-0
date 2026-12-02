"""tools/stages.py and tools/jobrec.py (review round 1): an exception ends a pipeline run as `failed`, not `running` (else every resume relaunches
it); a record resumed MAX_RESUMES times that dies again is not relaunched. In process, with the state dir under a temp dir."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    """tools/<name>.py by file (tools/ is not a package; stages.py puts tools/ on the path for its own imports, as tests/test_stages.py does)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


stages = _load("stages")
jobrec = sys.modules["jobrec"]


def test_an_exception_in_a_pipeline_marks_its_record_failed(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(stages, "_run_stages", boom)
    with pytest.raises(RuntimeError):
        stages.run("probe", ["true"], tmp_path / "out", cwd=ROOT, record=True, record_id="probe-exc-1")
    assert jobrec.load("probe-exc-1")["state"] == "failed"


def test_a_record_that_has_died_max_resumes_times_is_not_relaunched(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    dead_pid = subprocess.Popen(["true"])  # a pid that no longer exists once it has exited
    dead_pid.wait()
    stages = [{"n": 1, "cmd": "true", "log": "1.log", "state": "running"}]
    rec = jobrec.start("probe", jobrec.head_sha(ROOT), ROOT, tmp_path / "status.json", ["uv"], None, stages, 1, rid="probe-cap-1",
                       state="running", pid=dead_pid.pid)
    rec["resumes"] = jobrec.MAX_RESUMES
    jobrec.save(rec)

    def no_relaunch(*_a, **_k):
        raise AssertionError("relaunched a record that already resumed MAX_RESUMES times")

    monkeypatch.setattr(jobrec, "_spawn", no_relaunch)
    assert jobrec.resume({"probe": ["true"]}, dry=False) == 0
    assert jobrec.load("probe-cap-1")["state"] == "failed"
