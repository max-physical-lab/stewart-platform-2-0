"""host/served/realrun.py RealRunner.tick: the jump guard's reference (the last angles sent) is let go only when the G474 itself says its
drives are not following. A host-side stale status (host/machine/realmachine.py status: no STATUS for LINK_TIMEOUT, the host's own stall)
reads `fault` for a tick while the G474 still plays; judging the next tick against the drives' read (ENABLE_GAP) killed the host mid-chirp
(12-05 c1205g: a 187 ms GC stall, then 4.0° from the read lagging a 2.7 Hz chirp)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.clock import Clock
from host.base.linkvocab import Status
from host.served.realrun import RealRunner
from tests.machinestub import MachineStub


class _Machine(MachineStub):
    def __init__(self):
        super().__init__()
        self.st = Status(t=np.zeros(6), q=np.zeros(6), state="on")
        self.g474 = "on"  # the state the G474's own latest STATUS says
        self.sent: list = []
        self.reader_failed = None

    @property
    def msg(self):
        return SimpleNamespace(status=replace(self.st, state=self.g474))

    def status(self):
        return self.st

    def send(self, q, t=None):
        self.sent.append((t, np.array(q)))


class _Host:
    rebased = 0
    mode = None

    def __init__(self):
        self.q = np.zeros(6)

    def tick(self, t, st):
        return self.q.copy()


def stale_status_runner():
    m, h = _Machine(), _Host()
    return RealRunner(cast(Any, h), cast(Any, m), Clock(), rate=800.0), m, h


def test_a_stale_status_keeps_the_reference():
    r, m, h = stale_status_runner()
    r.tick(0.0)
    h.q[:] = np.radians(0.5)
    r.tick(1 / 800)
    m.st = replace(
        m.st, state="fault", fault="link lost: no status for 190 ms (the G474 last said on)"
    )  # the host's stall
    r.tick(0.19)
    m.st = replace(m.st, state="on", fault=None, q=np.zeros(6))  # the drives' read lags the target by 4°
    h.q[:] = np.radians(4.0)
    r.tick(0.19 + 1 / 800)  # judged against the last sent (0.5°, 3.5° in 20 capped ticks), not the read's 3°: no death


def test_a_real_stop_lets_the_reference_go():
    r, m, h = stale_status_runner()
    r.tick(0.0)
    m.st, m.g474 = replace(m.st, state="stopped"), "stopped"
    r.tick(0.1)
    m.st, m.g474 = replace(m.st, state="on"), "on"
    h.q[:] = np.radians(4.0)
    with pytest.raises(RuntimeError, match="the drives' read"):
        r.tick(0.2)
