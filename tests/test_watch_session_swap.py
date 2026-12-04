"""The watchdog (host/served/reallive.py RealLive._watch, host/served/realhold.py watch) judges the session as it is at each pass: a demote or a
relink's adoption swaps live.session (a sim reset, a replug). Read once at the thread's start, the host was the old session's, and on SIM after
a reset every finished Go stayed in the frame as a move and nothing held it (2026-12-05)."""

import threading
from types import SimpleNamespace
from typing import Any, cast

from host.served import realmove
from host.served.reallive import RealLive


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
    host = SimpleNamespace(mode=realmove.Go(cast(Any, plan), t0=0.0), t=1.0 if over else 0.1, lost=None)
    return SimpleNamespace(host=host, runner=SimpleNamespace(lock=_Passed()), log=SimpleNamespace(add=lambda *a, **k: None))


def test_the_watchdog_holds_a_finished_move_on_the_session_swapped_in_after_it_started():
    old, new = _session(over=False), _session(over=True)
    held: list = []
    live = SimpleNamespace(
        session=old,
        started_by=None,
        lease=SimpleNamespace(holder=None),
        trial=None,
        meter=None,
        recording=None,
        session_rec=None,
        _finishing=None,
        _stop=threading.Event(),
        _out=lambda m: held.append(("out", m)),
    )

    def hold(why=None, keep_label=False, stopped=False):
        held.append(live.session)
        live._stop.set()

    live.hold = hold
    t = threading.Thread(target=RealLive._watch, args=(cast(Any, live),), daemon=True)
    t.start()
    assert old.runner.lock.taken.wait(5.0)  # a pass on the old session (its move not over: nothing held)
    live.session = new  # the swap (a demote, then the relink's adoption), the thread already running
    t.join(5.0)
    assert not t.is_alive(), "the watchdog never held the new session's finished move"
    assert held == [new]
