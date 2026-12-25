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
from host.session import modectx, modegate
from host.session.scriptrun import ScriptRun
from tests.readiness_fixtures import readiness_session
from tests.livestub import live_stub


def _rep(live):
    return modegate.report(live, modegate.Revisions())


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)
    return tmp_path


def _live(session: Any = None, stage_max: str = "S1") -> Any:
    return live_stub(spec=SimpleNamespace(kind="real"), stage_max=stage_max, session=session)


def _codes(doc: Any, mode: str = "balance") -> list[str]:
    return [x["code"] for x in doc["modes"][mode]["missing"]]


def _cal(tmp_path: Path, steps: list[str], zero: list[float] | None = None) -> None:
    doc = {
        "version": 1,
        "kind": "real",
        "seq": 1,
        "steps": {k: {"status": "done", "seq": i + 1} for i, k in enumerate(steps)},
    }
    if zero is not None:
        doc["zero"] = zero
    (tmp_path / "calibration.json").write_text(json.dumps(doc))


def test_a_corrupt_calibration_is_refused_with_its_read_error_and_not_as_power_off(tmp_path):
    """Finding 4: the file cannot be parsed: every mode that needs the machine says so with the error; power is not blamed."""
    (tmp_path / "calibration.json").write_text("{not json")
    doc = _rep(_live(readiness_session("on")))
    assert _codes(doc) == ["unreadable"]
    why = doc["modes"]["balance"]["missing"][0]["why"]
    assert "calibration.json" in why and "cannot be read" in why
    assert "power" not in _codes(doc) and "the machine is off" not in json.dumps(doc)


def test_a_calibration_that_reads_feeds_the_gate_its_steps_and_signature(tmp_path, monkeypatch):
    """Finding 5: the calibration is an input to the gate through the real snapshot (not a monkeypatched document)."""
    monkeypatch.setitem(modegate.STEP_NEEDS, "balance", ("can",))
    doc_none = _rep(_live(readiness_session("on")))
    assert "step" in _codes(doc_none)  # no file: the step is todo
    _cal(tmp_path, ["can"], zero=[0.0])
    snap = modegate.snapshot(_live(readiness_session("on")))
    assert snap.steps.get("can") == "done" and snap.sig != "none"
    doc = _rep(_live(readiness_session("on")))
    assert "step" not in _codes(doc)
    sig_a = snap.sig
    _cal(tmp_path, ["can"], zero=[1.0])
    assert modegate.snapshot(_live(readiness_session("on"))).sig != sig_a  # what the ladder's evidence must match


def test_with_the_link_down_the_supply_switch_is_not_known(tmp_path, monkeypatch):
    s = readiness_session("fault")
    s.machine.motor_supply = lambda: "off"
    assert modegate.snapshot(_live(s)).motor == "off"
    s.machine.lost = "silent 250 ms"
    assert modegate.snapshot(_live(s)).motor is None  # (the last word heard is stale)


def test_a_running_script_and_proven_whole_turns_are_read_off_the_session():
    s = readiness_session("on")
    s.host.mode = object.__new__(ScriptRun)
    s.machine = SimpleNamespace(
        **{**vars(s.machine), "zeros_unverified": "a doubt", "turns_proven": True, "turns_epoch": 0}
    )
    doc = _rep(_live(s))
    assert _codes(doc, "move") == ["busy"] and _codes(doc, "stream") == ["zeros", "busy"]


def test_the_calibration_is_read_once_per_change_of_its_file(tmp_path, monkeypatch):
    """Finding 7: unchanged bytes are not re-read per frame; a rewritten file (new mtime) is read again."""
    _cal(tmp_path, ["can"])
    reads = {"n": 0}
    real = modegate.CalStore.read

    def counting(self):
        reads["n"] += 1
        return real(self)

    monkeypatch.setattr(modegate.CalStore, "read", counting)
    modegate.snapshot(_live(readiness_session("on")))
    first = reads["n"]  # (the store's read and the bring-up file's own read: a miss costs these)
    for _ in range(3):
        modegate.snapshot(_live(readiness_session("on")))
    assert reads["n"] == first
    _cal(tmp_path, [])  # rewritten: no steps now
    st = os.stat(tmp_path / "calibration.json")
    os.utime(tmp_path / "calibration.json", ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert modegate.snapshot(_live(readiness_session("on"))).steps.get("can") in (None, "todo")
    assert reads["n"] > first


def test_the_ladder_is_parsed_once_per_file_change(tmp_path, monkeypatch):
    """Finding 7: the ladder's file is parsed once while it is unchanged (every frame reads it through Ladder.passed/done)."""
    path = tmp_path / "ladder.json"
    path.write_text(json.dumps({"schema": ladder.SCHEMA, "entries": []}))
    parses = {"n": 0}
    real = ladder.json.loads

    def counting(*a, **k):
        parses["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(ladder.json, "loads", counting)
    lad = Ladder(path, "real")
    for _ in range(5):
        lad.done("S2", "abc")
    assert parses["n"] == 1


def test_the_ladder_evidence_is_read_again_when_its_file_changes(tmp_path):
    """Finding 7: the ladder's parse is cached by the file's identity; a trial written by add() shows at once, and a file rewritten by
    anything else is read again (mtime moved)."""
    path = tmp_path / "ladder.json"
    lad = Ladder(path, "real")
    assert lad.done("S2", "abc") == 0.0
    lad.add(
        Evidence(
            stage="S2",
            mode="balance",
            machine="real",
            scale=1.0,
            secs=20.0,
            ended="done",
            ok=True,
            checks=[],
            sig="abc",
            at="2026-12-02T00:00:00Z",
        )
    )
    assert lad.done("S2", "abc") == 1.0  # written by this process: the cache is refreshed by the write
    path.write_text(json.dumps({"schema": ladder.SCHEMA, "entries": []}))
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert Ladder(path, "real").done("S2", "abc") == 0.0


def test_a_ladder_the_host_cannot_read_is_a_refusal_of_its_mode(tmp_path, monkeypatch):
    """Finding 2 (the document's side): the mode whose view reads the broken ladder is refused with the read error; the others are not.
    Since #623 no rule of `missing` reads it: the scale view does, once nothing else is missing."""
    (tmp_path / "ladder.json").write_text("{not json")
    monkeypatch.setattr(modectx, "tilt_cap", lambda plant: (0.2, None))
    session = readiness_session("on", built=True)
    session.runner.sensor = SimpleNamespace(fault=None, state="live")  # the camera is live: Balance is S2
    doc = _rep(_live(session, stage_max="S2"))
    assert _codes(doc) == ["unreadable"]
    assert "ladder.json" in doc["modes"]["balance"]["missing"][0]["why"]
    assert doc["modes"]["idle"]["ok"] is True  # (the run modes never read the ladder)


def test_a_dead_camera_refuses_balance_with_its_reason(monkeypatch):
    """#1970: what the camera says of itself is the one word the readiness reads, its state and its fault."""
    monkeypatch.setattr(modectx, "tilt_cap", lambda plant: (0.2, None))
    session = readiness_session("on", built=True)
    session.runner.sensor = SimpleNamespace(fault="no line from camd for 0.5 s", state="dead")
    doc = _rep(_live(session, stage_max="S2"))
    assert _codes(doc) == ["camera"]
    assert doc["modes"]["balance"]["missing"][0]["why"] == ("camera is dead: no line from camd for 0.5 s")
    session.runner.sensor = SimpleNamespace(fault=None, state="idle")  # (let go: the next run opens it again)
    assert _codes(_rep(_live(session, stage_max="S2"))) == []
