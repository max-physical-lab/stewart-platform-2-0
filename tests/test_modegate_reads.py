"""host/session/modegate.py reads the machine's files through the real snapshot: a calibration the host cannot read is a refusal that says
why (code unreadable), never a silent 'the machine is off'; a calibration that reads says where its zero came from; and the
per-file reads are cached by the file's identity (inode, mtime, size), so a rewritten file is read again and an unchanged one is not."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from host.session import modectx, modegate
from host.session.scriptrun import ScriptRun
from tests.readiness_fixtures import readiness_session
from tests.livestub import live_stub, resting_machine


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


def _cal(tmp_path: Path, rev: int) -> None:
    zero = {"rev": rev, "actor": "host:rezero", "at": "2026-12-13T10:00:00"}
    (tmp_path / "calibration.json").write_text(json.dumps({"version": 1, "host_writes": {"zero": zero}}))


def test_a_corrupt_calibration_is_refused_with_its_read_error_and_not_as_power_off(tmp_path):
    """Finding 4: the file cannot be parsed: every mode that needs the machine says so with the error; power is not blamed."""
    (tmp_path / "calibration.json").write_text("{not json")
    doc = _rep(_live(readiness_session("on")))
    assert _codes(doc) == ["unreadable"]
    why = doc["modes"]["balance"]["missing"][0]["why"]
    assert "calibration.json" in why and "cannot be read" in why
    assert "power" not in _codes(doc) and "the machine is off" not in json.dumps(doc)


def test_with_the_link_down_the_supply_switch_is_not_known(tmp_path, monkeypatch):
    s = readiness_session("fault")
    s.machine.motor_supply = lambda: "off"
    assert modegate.snapshot(_live(s)).motor == "off"
    s.machine.lost = "silent 250 ms"
    assert modegate.snapshot(_live(s)).motor is None  # (the last word heard is stale)


def test_a_running_script_and_proven_whole_turns_are_read_off_the_session():
    s = readiness_session("on")
    s.host.mode = object.__new__(ScriptRun)
    s.machine = resting_machine(zeros_unverified="a doubt", turns_proven=True)
    doc = _rep(_live(s))
    assert _codes(doc, "move") == ["busy"] and _codes(doc, "stream") == ["zeros", "busy"]


def test_the_calibration_is_read_once_per_change_of_its_file(tmp_path, monkeypatch):
    """Finding 7: unchanged bytes are not re-read per frame; a rewritten file (new mtime) is read again."""
    _cal(tmp_path, 7)
    reads = {"n": 0}
    real = modegate.CalStore.read

    def counting(self):
        reads["n"] += 1
        return real(self)

    monkeypatch.setattr(modegate.CalStore, "read", counting)
    zero = modegate.snapshot(_live(readiness_session("on"))).zero
    assert zero is not None and zero["rev"] == 7
    first = reads["n"]
    for _ in range(3):
        modegate.snapshot(_live(readiness_session("on")))
    assert reads["n"] == first
    _cal(tmp_path, 8)
    st = os.stat(tmp_path / "calibration.json")
    os.utime(tmp_path / "calibration.json", ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    zero = modegate.snapshot(_live(readiness_session("on"))).zero
    assert zero is not None and zero["rev"] == 8
    assert reads["n"] > first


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
