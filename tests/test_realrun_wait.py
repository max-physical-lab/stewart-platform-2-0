"""The tick's wait (host/served/realrun.py RealRunner.wait_until): it sleeps to the deadline, in slices of at most SLICE wall s, and returns on
stop. Broken variants: the spin it replaced (a sleep(0) loop: many zero sleeps), a wait without the slice cap (one long sleep on a slow
clock: a new scale or a stop unseen for it), a wait deaf to stop (it sleeps to the deadline after stop())."""

from __future__ import annotations

from typing import Any, cast

from host.served import realrun
from host.served.realrun import SLICE
from tests.test_real_jump_guard import Machine, runner


class Slow:
    """A link clock at `k` × wall time; time.sleep advances it."""

    def __init__(self, k: float):
        self.t, self.k = 0.0, k

    def now(self) -> float:
        return self.t

    def wall(self, dt: float) -> float:
        return dt / self.k


def _waited(monkeypatch, k: float, until: float, stop_after: int | None = None) -> list[float]:
    clock, slept = Slow(k), []
    r = runner(cast(Any, Machine()))
    r.clock = cast(Any, clock)

    def sleep(s: float) -> None:
        slept.append(s)
        clock.t += s * clock.k
        if stop_after is not None and len(slept) >= stop_after:
            r.stop()

    monkeypatch.setattr(realrun.time, "sleep", sleep)
    r.wait_until(until)
    return slept


def test_a_wait_sleeps_to_the_deadline_without_spinning(monkeypatch):
    slept = _waited(monkeypatch, 1.0, 1.25e-3)
    assert slept == [1.25e-3]  # one sleep, the whole way: no zero-length polls


def test_a_slow_clock_is_slept_in_slices(monkeypatch):
    slept = _waited(monkeypatch, 0.001, 1.25e-3)  # one period at timescale 0.001: 1.25 wall s
    assert max(slept) <= SLICE and abs(sum(slept) - 1.25) < 1e-9


def test_a_stop_ends_the_wait(monkeypatch):
    slept = _waited(monkeypatch, 0.001, 1.25e-3, stop_after=2)
    assert len(slept) == 2  # returns at the stop, not at the deadline
