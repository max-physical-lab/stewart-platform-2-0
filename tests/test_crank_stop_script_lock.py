"""Round 10 B2: a crank stopScript does not wait for the engine's lock beyond STOP_WAIT_S. A zero holding the lock hands the stop to a
thread (the Stop's token held until it is applied); the handler returns without the zero. A stop with nothing running is said to its page.
Structure, not timing: the lock is held by the test and released by the test, so each claim is an ordering of events."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from host.session import scriptverb
from tests.livestub import live_stub, stops_for

WAIT = 10.0  # s: a bound on an event that must come (a hang fails here); never a pause a passing test waits out
HELD = 2.0  # s: a join that a held lock must outlast: the handed-off stop is still alive after it


def _live(lock: threading.Lock, running: bool, out: list, freed: threading.Event):
    calls: list = []

    def script_stop_state(why):
        calls.append(
            ("script_stop", freed.is_set())
        )  # (the drop's state is taken only once the zero has released the lock)
        return running, lambda: None

    crank = SimpleNamespace(
        lock=lock, settle_trim=lambda: False, script_stop_state=script_stop_state, settle_refusal=lambda: None
    )
    live = live_stub(crank=crank, _out=out.append, end=SimpleNamespace(guarded=lambda fn, name: fn))
    live.stops = stops_for(live)
    return live, calls


def _stop_on_its_own_thread(live) -> threading.Thread:
    """The stopScript handler, run on a thread of its own: a handler that waited for the lock would stay alive, and this join would say so."""
    handler = threading.Thread(target=scriptverb.stop_script, args=(live, 1, {"type": "stopScript"}), daemon=True)
    handler.start()
    handler.join(WAIT)
    assert not handler.is_alive(), "the stopScript handler is still waiting for the engine's lock"
    return handler


def _handed_off(before: set[threading.Thread]) -> threading.Thread:
    """The one thread the handler started (the deferred stop)."""
    new = [t for t in threading.enumerate() if t not in before]
    assert len(new) == 1, f"expected one deferred stop thread, found {new}"
    return new[0]


def test_a_zero_holding_the_lock_does_not_hold_the_stop_handler():
    lock = threading.Lock()
    lock.acquire()  # a zero holds the engine's lock
    out: list = []
    freed = threading.Event()
    live, calls = _live(lock, running=True, out=out, freed=freed)
    before = set(threading.enumerate())
    _stop_on_its_own_thread(live)  # the handler returns while the zero still holds the lock
    deferred = _handed_off(before)
    assert live.stops.tokens == 1, "the deferred stop's token is not held while the lock is busy"
    deferred.join(HELD)
    assert deferred.is_alive(), "the deferred stop ran while the zero still held the lock"
    assert calls == [], "the script was stopped before the lock freed"
    freed.set()
    lock.release()
    deferred.join(WAIT)
    assert not deferred.is_alive()
    assert calls == [("script_stop", True)], "the script was stopped before the lock freed"
    assert live.stops.tokens == 0, "the deferred stop's token was not given back"
    assert out == [], "a stop that ran is not refused"


def test_a_deferred_stop_with_no_script_running_is_said_to_its_page():
    lock = threading.Lock()
    lock.acquire()
    out: list = []
    freed = threading.Event()
    live, _ = _live(lock, running=False, out=out, freed=freed)
    before = set(threading.enumerate())
    _stop_on_its_own_thread(live)
    deferred = _handed_off(before)
    freed.set()
    lock.release()
    deferred.join(WAIT)
    assert not deferred.is_alive()
    assert any(f.get("type") == "error" and "no script is running" in f.get("message", "") for f in out), out
    assert live.stops.tokens == 0
