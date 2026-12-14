"""host/served/realrun.py RealRunner.loop puts each overrun down to what held the tick before it (#606, #643): the loop's own wiring of
`late_cause` (the tick's lock wait and work, in that order), run on a scripted clock. `late_cause` alone is pinned in tests/test_realsensor.py."""

from collections import deque
from types import SimpleNamespace
from typing import Any

import pytest

from host.served import realrun
from host.served.realrun import RealRunner

PERIOD = 1.25  # (not 1.0: a hard-coded period would call the 'wake' row an overrun's lock wait)


class Scripted:
    """A clock whose now() hands out the next scripted instant."""

    def __init__(self, times):
        self.times = deque(times)

    def now(self) -> float:
        return self.times.popleft()


@pytest.mark.parametrize(
    "waited, worked, cause",
    [(1.2, 0.2, "lock"), (0.1, 1.3, "work"), (0.9, 0.2, "wake"), (0.7, 0.7, "lock")],
)
def test_the_loop_counts_an_overrun_under_the_cause_the_tick_before_it_gave(monkeypatch, waited, worked, cause):
    monkeypatch.setattr(realrun, "tick_thread_qos", lambda: None)
    monkeypatch.setattr(realrun, "tick_thread_time_constraint", lambda *a: None)
    # (the constructor reads the clock once) tick 1 at t=0: `waited` for the lock, then `worked`; tick 2 starts a whole period + 0.05 after tick 1's slot (an overrun)
    t2 = PERIOD + PERIOD + 0.05
    clock = Scripted([0.0, 0.0, waited, waited + worked, t2, t2, t2])
    machine: Any = SimpleNamespace(reader_failed=None, link=None)  # (link None: no device, ServedMachine.link)
    r = RealRunner(SimpleNamespace(), machine, clock, rate=1 / PERIOD)  # pyright: ignore[reportArgumentType]  # a stub host: the loop only ticks it
    r.next = 0.0
    ticks = []
    r.wait_until = lambda t: None

    def tick(t):  # (the second tick ends the loop)
        ticks.append(t)
        if len(ticks) == 2:
            r.stop()

    r.tick = tick
    r.loop()
    assert len(ticks) == 2 and r.overruns == 1
    assert r.late_by == {"lock": 0, "work": 0, "wake": 0} | {cause: 1}
