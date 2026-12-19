"""REAL open refuses a calibration without meta.fw (#1565): the daemon skips the firmware check when it has no expected fw."""

from typing import cast

import pytest

from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.link import calmodel
from host.session import machsel

GOOD = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
}


class _Built(Exception):
    """Raised by the stubbed RtMachine: the open got past the firmware gate."""


def _open(monkeypatch, meta):
    monkeypatch.setattr(machsel.rtenv, "real_refusal", lambda: None)
    monkeypatch.setattr(machsel.rtenv, "enabled", lambda _kind: True)
    monkeypatch.setattr(machsel.rtenv, "binary", lambda: None)

    def built(*_a, **_k):
        raise _Built()

    monkeypatch.setattr(machsel, "RtMachine", built)
    calib = calmodel.validate({**GOOD, "meta": meta})
    spec = machsel.parse("real:sn:TEST0001")
    # the daemon's raw log path (a REAL open needs one); only raw_base is read before the gate's refusal or the stubbed RtMachine
    log = cast(EventLog, type("Log", (), {"raw_base": "/tmp/unused.raw"})())
    return machsel._open_link(spec, calib, Clock(), log, "/dev/null", None, frozenset())


@pytest.mark.parametrize("meta", [{}, {"by": "test"}, {"fw": None}])
def test_a_real_open_without_meta_fw_is_refused_before_any_link(monkeypatch, meta):
    with pytest.raises(machsel.MachineRefused, match="meta.fw"):
        _open(monkeypatch, meta)


def test_a_real_open_with_meta_fw_passes_the_gate(monkeypatch):
    with pytest.raises(_Built):
        _open(monkeypatch, {"fw": "0xA4D43B18"})
