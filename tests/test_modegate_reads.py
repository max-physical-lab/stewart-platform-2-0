"""host/session/modegate.py reads the machine's files through the real snapshot: a calibration the host cannot read is a refusal that says
why (code unreadable), never a silent 'the machine is off'; a calibration that reads feeds the gate (steps, signature); and the
per-file reads are cached by the file's identity (inode, mtime, size), so a rewritten file is read again and an unchanged one is not."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from host.safety import ladder
from host.safety.ladder import Evidence, Ladder
from host.session import modegate


def _rep(live):
    return modegate.report(live, modegate.Revisions())



@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)
    return tmp_path


def _session(power: str = "on") -> Any:
    host = SimpleNamespace(lost=None, lost_camera=None, mode=None)
    return SimpleNamespace(host=host, runner=SimpleNamespace(sensor=None), ball="golf", _twin=None,
                           status=lambda: SimpleNamespace(state=power))


def _live(session: Any = None, stage_max: str = "S1") -> Any:
    return SimpleNamespace(spec=SimpleNamespace(kind="real"), rig_kind="platform", stage_max=stage_max, session=session)


def _codes(doc: Any, mode: str = "balance") -> list[str]:
    return [x["code"] for x in doc["modes"][mode]["missing"]]


def _cal(tmp_path: Path, steps: list[str], zero: list[float] | None = None) -> None:
    doc = {"version": 1, "kind": "real", "seq": 1, "steps": {k: {"status": "done", "seq": i + 1} for i, k in enumerate(steps)}}
    if zero is not None:
        doc["zero"] = zero
    (tmp_path / "calibration.json").write_text(json.dumps(doc))


def test_a_corrupt_calibration_is_refused_with_its_read_error_and_not_as_power_off(tmp_path):
    """Finding 4: the file cannot be parsed: every mode that needs the machine says so with the error; power is not blamed."""
    (tmp_path / "calibration.json").write_text("{not json")
    doc = _rep(_live(_session("on")))
    assert _codes(doc) == ["unreadable"]
    why = doc["modes"]["balance"]["missing"][0]["why"]
    assert "calibration.json" in why and "cannot be read" in why
    assert "power" not in _codes(doc) and "the machine is off" not in json.dumps(doc)
    refusal = modegate.refusal(doc, "balance")
    assert refusal is not None and "unreadable" in refusal


def test_a_calibration_that_reads_feeds_the_gate_its_steps_and_signature(tmp_path, monkeypatch):
    """Finding 5: the calibration is an input to the gate through the real snapshot (not a monkeypatched document)."""
    monkeypatch.setitem(modegate.STEP_NEEDS, "balance", ("can",))
    doc_none = _rep(_live(_session("on")))
    assert "step" in _codes(doc_none)  # no file: the step is todo
    _cal(tmp_path, ["can"], zero=[0.0])
    snap = modegate.snapshot(_live(_session("on")))
    assert snap.steps.get("can") == "done" and snap.sig != "none"
    doc = _rep(_live(_session("on")))
    assert "step" not in _codes(doc)
    sig_a = snap.sig
    _cal(tmp_path, ["can"], zero=[1.0])
    assert modegate.snapshot(_live(_session("on"))).sig != sig_a  # what the ladder's evidence must match


def test_the_ladder_evidence_is_read_again_when_its_file_changes(tmp_path):
    """Finding 7: the ladder's parse is cached by the file's identity; a trial written by add() shows at once, and a file rewritten by
    anything else is read again (mtime moved)."""
    path = tmp_path / "ladder.json"
    lad = Ladder(path, "real")
    assert lad.done("S2", "abc") == 0.0
    lad.add(Evidence(stage="S2", mode="balance", machine="real", scale=1.0, secs=20.0, ended="done", ok=True,
                     checks=[], sig="abc", at="2026-12-02T00:00:00Z"))
    assert lad.done("S2", "abc") == 1.0  # written by this process: the cache is refreshed by the write
    path.write_text(json.dumps({"schema": ladder.SCHEMA, "entries": []}))
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert Ladder(path, "real").done("S2", "abc") == 0.0


def test_a_ladder_the_host_cannot_read_is_a_refusal_of_its_mode(tmp_path):
    """Finding 2 (the document's side): the mode whose rule reads the broken ladder is refused with the read error; the others are not."""
    (tmp_path / "ladder.json").write_text("{not json")
    session = _session("on")
    session.runner.sensor = SimpleNamespace(fault=None, state="live")  # the camera is live: Balance is S2, which reads the ladder
    doc = _rep(_live(session, stage_max="S2"))
    assert _codes(doc) == ["unreadable"]
    assert "ladder.json" in doc["modes"]["balance"]["missing"][0]["why"]
    assert doc["modes"]["idle"]["ok"] is True  # (the run modes never read the ladder)
