"""A REAL machine on the rtcore daemon runs with the raw link log or does not start (#1319, rule 13).

The daemon writes the raw log under the session's event-log path (`--raw-base`, host/rtclient/conn.py); an event log with no path has no raw
base, so a REAL open would run with no raw log and nothing would say so. machsel refuses it, naming the fix, and builds no machine. The
machine is a recorder: nothing is launched."""

from __future__ import annotations

from typing import NoReturn

import pytest

from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.link import calmodel
from host.session import machsel
from tests.calfixtures import GOOD

REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem-test", None)


class _Reached(Exception):
    """Raised by the RtMachine recorder: the open stopped at the point where the daemon's machine would have been built."""


def _recorder(built: list[str]):
    def build(*_args: object, **_kwargs: object) -> NoReturn:
        built.append("RtMachine")
        raise _Reached

    return build


@pytest.fixture(autouse=True)
def daemon(tmp_path, monkeypatch):
    """The REAL runner check passes (the daemon file, the only runner), so the raw-log check is the only gate under test."""
    path = tmp_path / "sp2-daemon-abc"
    path.write_bytes(b"")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(path))


def _open(log: EventLog | None):
    calib = calmodel.validate({**GOOD, "meta": {**GOOD["meta"], "fw": "0xA4D43B18"}})
    return machsel.open_machine(REAL, calib, Clock(), log)


def test_a_real_open_without_a_raw_log_base_is_refused_naming_the_fix_and_builds_no_machine(monkeypatch):
    built: list[str] = []
    monkeypatch.setattr(machsel, "RtMachine", _recorder(built))
    no_path = EventLog(clock=Clock(), raw=True, raw_by_daemon=True)  # an event log with no file: no raw base
    for log in (None, no_path):
        with pytest.raises(machsel.MachineRefused) as refused:
            _open(log)
        msg = str(refused.value)
        assert "raw" in msg and "event-log path" in msg, msg  # what is missing, and the fix
    assert built == []


def test_a_real_open_with_a_raw_log_base_goes_on_to_the_daemons_machine(tmp_path, monkeypatch):
    built: list[str] = []
    monkeypatch.setattr(machsel, "RtMachine", _recorder(built))
    log = EventLog(tmp_path / "events.jsonl", Clock(), raw=True, raw_by_daemon=True)
    try:
        assert log.raw_base is not None
        with pytest.raises(_Reached):
            _open(log)
    finally:
        log.close()
    assert built == ["RtMachine"]
