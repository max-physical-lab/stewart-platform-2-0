"""The watchdog (host/served/reallive.py RealLive.watchdog, host/served/realhold.py watch) judges the session as it is at each pass: a demote or a
relink's adoption swaps live.session (a sim reset, a replug). Read once at the thread's start, the host was the old session's, and on SIM after
a reset every finished Go stayed in the frame as a move and nothing held it (2026-12-05)."""

import threading
from types import SimpleNamespace
from typing import Any, cast

from host.served import realmove
from host.served.reallive import RealLive
from tests.livestub import session_stub


class _Passed:
    """The runner's lock: says when a pass has taken it (the watchdog has run on that session)."""

    def __init__(self):
        self.taken = threading.Event()

    def __enter__(self):
        self.taken.set()

    def __exit__(self, *exc):
        return False


def _session(over: bool):
    plan = SimpleNamespace(T=0.5)
    host = SimpleNamespace(power="on", mode=realmove.Go(cast(Any, plan), t0=0.0), t=1.0 if over else 0.1, lost=None)
    return session_stub(host=host, runner=SimpleNamespace(lock=_Passed(), failed=None, trips=0, trips_held=0))


def test_the_watchdog_holds_a_finished_move_on_the_session_swapped_in_after_it_started():
    old, new = _session(over=False), _session(over=True)
    held: list = []
    stop = threading.Event()
    live = SimpleNamespace(
        session=old,
        started_by=None,
        lease=SimpleNamespace(holder=None),
        trial=None,
        meter=None,
        recording=None,
        current_trial=None,
        session_rec=None,
        _finishing=None,
        _stop=stop,
        _out=lambda m: held.append(("out", m)),
    )

    def hold(why=None, keep_label=False, stopped=False):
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
    """#417 review r1: the runner's trip (host/served/realrun.py _trip) puts the host in Hold itself; the watchdog then holds the session the
    one way (RealLive.hold: the trial, the leader and the recording ended, the pages told), once per trip, with the guard's words."""
    from host.served import realhold
    from host.session.host import Hold

    run = SimpleNamespace(lock=_Passed(), failed=None, trips=1, trips_held=0, tripped="the commanded crank accelerates 31,000 deg/s²")
    s = session_stub(host=SimpleNamespace(power="on", mode=Hold([0.0] * 6), t=1.0, lost=None), runner=run)
    held: list = []
    live = SimpleNamespace(
        session=s,
        started_by=None,
        lease=SimpleNamespace(holder=None),
        trial=None,
        meter=None,
        recording=None,
        current_trial=None,
        session_rec=None,
        _finishing=None,
        _out=lambda m: held.append(("out", m)),
        hold=lambda why=None, keep_label=False, stopped=False: held.append(why),
    )
    realhold.watch(live)
    realhold.watch(live)  # (the same trip: not held again)
    assert held == ["guard trip: the commanded crank accelerates 31,000 deg/s²"] and run.trips_held == 1
    run.trips = 2
    realhold.watch(live)
    assert len(held) == 2
