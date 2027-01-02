"""A recovery move that the host holds (#1891), through the real sp2-daemon on the fake board of tests/test_rtclient_e2e.py: the cause its stop is
logged under and who the machine says stopped it. The runner's own `hold` row: tests/test_stop_rests.py."""

from __future__ import annotations

import time

import numpy as np

from core.rig import rig_of
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from kin.crank import CrankIK
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until
from hwc.motor.linkvocab import config_crc
from host.base.machines import QOK_ALL


def test_a_recovery_the_host_holds_stops_the_board_under_a_cause_of_its_own() -> None:
    """#1891, through the real sp2-daemon: a Hold during a recovery move is a power stop, as lost camera evidence is; the event log and the machine's
    stop tell the two apart."""
    ik = CrankIK(rig_of())
    q0 = ik.solve(np.zeros(6))
    board = FakeG474Pty(q0, config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3
        ).open()
        try:
            assert wait_until(lambda: machine.qok == QOK_ALL, 3.0)
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            client = machine.client
            assert client is not None
            dt = 1.0 / 400.0
            client.load_trajectory(
                24, dt, [[0.0, 0.0, (i * dt) ** 2, 0.0, 0.0, 0.0] for i in range(600)], recovery=True
            )
            client.rpc("start_recovery", {"traj_id": 24, "expires_at": time.monotonic() + 0.28})
            client.rpc("hold")
            assert wait_until(lambda: machine.status().state == "stopped", 1.0), "the board never took the stop"
            assert wait_until(lambda: machine.link.stopped is not None, 1.0)
            assert [e["cause"] for e in machine.log.events("stop")] == ["recovery_held"]
            assert machine.link.stopped is not None and machine.link.stopped.cause == "host"
            assert board.stops_seen == 1
        finally:
            machine.close()
    finally:
        board.close()
