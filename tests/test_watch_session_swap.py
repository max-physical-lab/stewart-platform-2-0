"""The watchdog (host/served/reallive.py RealLive.watchdog, host/served/realwatch.py watch) judges the session as it is at each pass: a demote or a
relink's adoption swaps live.session (a sim reset, a replug). Read once at the thread's start, the host was the old session's, and on SIM after
a reset every finished Go stayed in the frame as a move and nothing held it (2026-12-05)."""

import gc
import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.base import heap
from hwc.motor.linkvocab import Status
from host.machine.absent import AbsentMachine
from host.served import realmove
from host.served.reallive import RealLive
from tests.livestub import LeaseStub, live_stub, resting_machine, runner_stub, session_stub


class _Passed:
    """The runner's lock: says when a pass has taken it (the watchdog has run on that session)."""

    def __init__(self):
        self.taken = threading.Event()

    def __enter__(self):
        self.taken.set()

    def __exit__(self, *exc):
        return False


class _Plan:
    """A move of T 0.5 s whose end is the origin, where the plate is measured: a finished move is held where the plate has arrived (#1536)."""

    T = 0.5

    def __call__(self, t: float) -> np.ndarray:
        return np.zeros(6)


def _session(over: bool):
    host = SimpleNamespace(
        power="on",
        mode=realmove.Go(cast(Any, _Plan()), t0=0.0),
        t=1.0 if over else 0.1,
        lost=None,
        measured=lambda: np.zeros(6),
    )
    return session_stub(host=host, runner=runner_stub(lock=_Passed()))


def test_the_watchdog_holds_a_finished_move_on_the_session_swapped_in_after_it_started():
    old, new = _session(over=False), _session(over=True)
    held: list = []
    stop = threading.Event()
    live = live_stub(
        session=old,
        started_by=None,
        lease=LeaseStub(holder=None),
        current_trial=None,
        _finishing=None,
        _stop=stop,
        _out=lambda m: held.append(("out", m)),
    )

    def hold(why=None, label="idle", stopped=False, ends=None):
        held.append(live.session)
        stop.set()

    live.hold = hold
    t = threading.Thread(target=RealLive.watchdog, args=(cast(Any, live),), daemon=True)
    t.start()
    assert old.runner.lock.taken.wait(5.0)  # a pass on the old session (its move not over: nothing held)
    live.session = new  # the swap (a demote, then the relink's adoption), the thread already running
    t.join(5.0)
    assert not t.is_alive(), "the watchdog never held the new session's finished move"
    assert held == [new]


def test_a_guard_trip_is_held_once_through_the_one_hold_with_its_why():
    """#417 review r1: the runner's trip (hwc/serve/machine/runner.py _trip) puts the host in Hold itself; the watchdog then holds the session the
    one way (RealLive.hold: the trial, the leader and the recording ended, the pages told), once per trip, with the guard's words."""
    from host.served import realwatch
    from hwc.serve.machine.modes import Hold

    run = runner_stub(lock=_Passed(), trips=1, tripped="the commanded crank accelerates 31,000 deg/s²")
    s = session_stub(host=SimpleNamespace(power="on", mode=Hold([0.0] * 6), t=1.0, lost=None), runner=run)
    held: list = []
    live = live_stub(
        session=s,
        started_by=None,
        lease=LeaseStub(holder=None),
        current_trial=None,
        _finishing=None,
        _out=lambda m: held.append(("out", m)),
        hold=lambda why=None, label="idle", stopped=False, ends=None: held.append(why),
    )
    realwatch.watch(live)
    realwatch.watch(live)  # (the same trip: not held again)
    assert held == ["guard trip: the commanded crank accelerates 31,000 deg/s²"] and run.trips_held == 1
    run.trips = 2
    realwatch.watch(live)
    assert len(held) == 2


def test_no_full_collection_starts_while_the_session_is_powered_and_a_lost_device_gives_the_collector_back(monkeypatch):
    """One stops every thread of the hub, also the one that sends a balance its targets. With the device gone no `off` is ever heard, and the
    failed opens that follow are freed by that collection only (#398)."""
    from host.served import realwatch
    from hwc.serve.machine.modes import Hold

    monkeypatch.setattr(heap, "PROCESS", heap.Heap())  # a process of its own for this test
    heap.enable()
    was = gc.get_threshold()
    s = session_stub(
        host=SimpleNamespace(power="on", mode=Hold([0.0] * 6), t=1.0, lost=None), runner=runner_stub(lock=_Passed())
    )
    s.machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on"))
    live = live_stub(session=s, started_by=None, lease=LeaseStub(holder=None), current_trial=None, _finishing=None)
    try:
        realwatch.watch(live)
        assert gc.get_threshold() == (was[0], was[1], heap.NEVER)
        s.machine = AbsentMachine("unplugged", "no_board")
        realwatch.watch(live)
        assert gc.get_threshold() == was
    finally:
        gc.set_threshold(*was)
