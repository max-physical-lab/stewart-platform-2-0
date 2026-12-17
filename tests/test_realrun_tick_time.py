"""The time a tick is given (host/served/realrun.py RealRunner.loop, #782): the one the lock was taken at, so the STATUS it reads is never newer
than the tick's time. Broken variant: the time before the lock wait (a tick that waited 60 ms for a command or a plan stamps its STATUS 60 ms
early; the clock fit's uplink minimum (host/clock/model.py) then sits that far below the truth and its offset reads high for minutes)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.base.linkvocab import Status
from host.served import realrun
from host.served.realrun import RealRunner
from tests.machinestub import MachineStub

HOLD = 0.06  # wall s another thread holds the lock while a tick is due


class WallClock:
    def now(self) -> float:
        return time.monotonic()

    def wall(self, dt: float) -> float:
        return dt


class Machine(MachineStub):
    """Its STATUS read is stamped with the clock: when the tick read it."""

    def __init__(self, clock: WallClock):
        super().__init__()
        self.clock, self.read_at = clock, []

    def status(self):
        self.read_at.append(self.clock.now())
        return Status(np.zeros(6), np.zeros(6), state="off")

    @property
    def msg(self):
        return SimpleNamespace(status=Status(np.zeros(6), np.zeros(6), state="off"))

    def send(self, q, t=None):
        pass


class Host:
    rebased = 0
    mode = None  # no pose mode (the runner's host protocol)

    def __init__(self):
        self.ticks = []

    def tick(self, t, st):
        self.ticks.append(t)
        return np.zeros(6)


def test_a_tick_that_waited_for_the_lock_is_stamped_after_the_wait(monkeypatch):
    monkeypatch.setattr(realrun, "tick_thread_qos", lambda: None)
    monkeypatch.setattr(realrun, "tick_thread_time_constraint", lambda *a: None)
    clock = WallClock()
    machine, host = Machine(clock), Host()
    r = RealRunner(cast(Any, host), cast(Any, machine), cast(Any, clock), rate=100.0)
    held, release = threading.Event(), threading.Event()

    def hold():
        with r.lock:
            held.set()
            release.wait()

    h = threading.Thread(target=hold)
    h.start()
    held.wait()
    r.next = clock.now()  # a tick is due now, and the lock is held
    loop = threading.Thread(target=r.loop)
    loop.start()
    time.sleep(HOLD)
    release.set()
    h.join()
    time.sleep(0.05)
    r.stop()
    loop.join(2.0)
    assert host.ticks and len(host.ticks) == len(machine.read_at)
    assert all(t >= read - 1e-3 for t, read in zip(host.ticks, machine.read_at, strict=True)), (
        host.ticks[0],
        machine.read_at[0],
    )
