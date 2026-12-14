"""Item 5: a crank power Stop issued while a zero is being taken (zero_apply holds the engine's lock through rezero's I/O, which sleeps and
polls for seconds) reaches the G474 at once and returns within a bound far below that hold (Engine.request_stop, powerverb.power)."""

from __future__ import annotations

import threading
import time

import pytest
from tests.livestub import power_live
from host.session import powerverb
from tests.machinestub import MachineStub


@pytest.mark.timing  # a latency claim: the Stop is not held behind the zero's lock (a speed; oscar's clock)
def test_a_power_stop_during_a_zero_is_sent_without_waiting_for_the_engine_lock(monkeypatch):
    sent: list[tuple[str, float]] = []
    release = threading.Event()
    lock = threading.RLock()

    class _Machine(MachineStub):
        def __init__(self):
            super().__init__()
            self.sent = sent

        def power(self, action: str, leg: int | None = None):
            sent.append((action, time.monotonic()))

    from typing import Any

    from host.cranklevel.rigengine import Engine

    crank: Any = object.__new__(Engine)  # the real Engine's stop methods, on the attributes they read
    crank.m, crank.lock, crank.log, crank.settle, crank.s = _Machine(), lock, lambda *a, **k: None, None, None
    crank.c_deg, crank.ramp_deg = None, None
    sent = crank.m.sent
    live = power_live(crank)  # (the session's guard, a pass-through here)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    applied: list[str] = []
    monkeypatch.setattr(powerverb.rigverbs, "crank_power", lambda eng, action, leg, epoch=None: applied.append(action))

    def zero_apply():  # a zero taken: the engine's lock held through a long I/O stretch (the seconds rezero spends)
        with lock:
            release.wait(5.0)

    holder = threading.Thread(target=zero_apply, daemon=True)
    holder.start()
    time.sleep(0.05)  # the zero holds the lock now
    t0 = time.monotonic()
    powerverb.power(live, {"type": "power", "action": "stop"})
    elapsed = time.monotonic() - t0
    assert [a for a, _ in sent][:1] == ["stop"], "the G474 was not told to stop"
    assert elapsed < 0.5, f"the power Stop waited {elapsed:.2f} s for the zero's lock"
    release.set()
    holder.join(2.0)
    deadline = time.monotonic() + 2.0
    while not applied and time.monotonic() < deadline:
        time.sleep(0.01)
    assert applied == ["stop"], "the engine's stop was not applied once the zero released the lock"
