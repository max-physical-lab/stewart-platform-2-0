"""tests/emufix.py `sent_with_status`: what a tick was told, what it read and the state its board was in are that tick's own."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.base.linkvocab import Status
from host.rtclient.protocol import TapeSample
from host.served.rtrun import RtRunner
from tests.emufix import sent_with_status
from tests.livestub import host_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock

ENABLING, ON = 2, 3  # the tape's board state codes (rtcore protocol/telemetry.rs board_state_code)


class _Machine(MachineStub):
    """An RtMachine double whose ticks have their link time as host time, and whose newest status is already on."""

    def host_time(self, link_s: float) -> float:
        return link_s

    def status(self) -> Status:
        return Status(np.zeros(6), np.full(6, 0.5), state="on")


def _tick(link_s: float, q: float, read: float, board: int) -> TapeSample:
    return TapeSample(link_s, (q,) * 6, (read,) * 6, 1, board, 0x3F, (0.0,) * 6, link_s, (0.0,) * 6)


def test_a_tick_before_the_board_is_on_is_not_kept_as_an_on_tick_when_the_newest_status_is_ahead_of_it():
    machine = _Machine()
    runner = RtRunner(host_stub(), cast(Any, machine), ManualClock(), rate=800.0)
    machine.on_tape_cb = runner.on_tape
    with sent_with_status(cast(Any, SimpleNamespace(machine=machine, runner=runner))) as rows:
        machine.on_tape_cb([_tick(1.0, 0.0, 0.25, ENABLING), _tick(1.5, 0.25, 0.25, ON)])
        machine.on_tape_cb([_tick(float("nan"), 0.0, 0.0, ON)])
    machine.on_tape_cb([_tick(2.0, 0.0, 0.0, ON)])
    assert [(state, float(q[0]), float(read[0])) for q, read, state in rows] == [
        ("enabling", 0.0, 0.25),
        ("on", 0.25, 0.25),
    ]
    assert rows.times == [1.0, 1.5]
    assert machine.on_tape_cb == runner.on_tape and runner.tape_ticks == 4, (
        "the runner has every tick, before and after"
    )
