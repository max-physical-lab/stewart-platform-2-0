"""#1303 (behaviour:doubt_hook): on sp2-daemon a guard trip reaches the runner's doubt seam once, on its rising edge, from a real daemon on the
emulated G474 (host/served/rtrun.py on_telemetry). The keeper's side of the seam, every leg doubted and marked, is tests/test_rtrun_trip_doubt.py."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from host.rtclient.machine import RtMachine
from host.served.realsession import Session
from host.served.rtrun import RtRunner
from host.session import machsel
from tests.emufix import SCALE, powered
from tests.rtstub import sp2_daemon_binary
from tests.waiting import wait_until


def test_a_daemon_guard_trip_calls_the_doubt_seam_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False)
    try:
        runner = s.runner
        assert isinstance(s.machine, RtMachine) and isinstance(runner, RtRunner)
        calls: list[str] = []
        runner.doubt = calls.append  # (the seam the session wires to its keeper: keep_state)
        s.clock.sleep(3.0)
        s.drive_power("enable")
        assert s.wait_driving()
        q = np.asarray(s.machine.status().q, float)
        s.machine.send(
            q + np.radians([30.0, 0, 0, 0, 0, 0])
        )  # (a crank target 30 deg away in one step: the daemon's jump guard)
        wait_until(lambda: bool(calls), 10.0, "the daemon's trip at the seam", clock=s.clock)
        s.clock.sleep(1.0)  # (the trip stays latched in the telemetry: no second call)
        assert len(calls) == 1 and runner.tripped is not None, (calls, runner.tripped)
    finally:
        s.close()
