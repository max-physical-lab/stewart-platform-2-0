"""Round 10 B2: a crank stopScript does not wait for the engine's lock beyond STOP_WAIT_S. A zero holding the lock hands the stop to a thread
(the Stop's token held until it is applied); the handler returns at once. A stop with nothing running is said to its page."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from host.session import scriptverb
from tests.livestub import live_stub, stops_for


def _live(lock: threading.Lock, running: bool, out: list):
    calls: list = []

    def script_stop(why):
        calls.append(("script_stop", round(time.monotonic() - t0, 3)))
        return running

    crank = SimpleNamespace(lock=lock, settle_trim=lambda: False, script_stop=script_stop, settle_refusal=lambda: None)
    live = live_stub(crank=crank, _out=out.append, _guarded=lambda fn, name: fn)
    live.stops = stops_for(live)
    return live, calls


t0 = 0.0


def test_a_zero_holding_the_lock_does_not_hold_the_stop_handler():
    global t0
    lock = threading.Lock()
    lock.acquire()
    out: list = []
    live, calls = _live(lock, running=True, out=out)
    t0 = time.monotonic()
    timer = threading.Timer(2.0, lock.release)
    timer.start()
    scriptverb.stop_script(live, page=1, msg={"type": "stopScript"})
    returned = round(time.monotonic() - t0, 3)
    assert returned < 0.5, f"the stopScript handler waited {returned} s for the engine's lock"
    assert live.stops.tokens == 1, "the deferred stop's token is not held while the lock is busy"
    timer.join()
    end = time.monotonic() + 3
    while live.stops.tokens != 0 and time.monotonic() < end:
        time.sleep(0.01)
    assert calls and calls[0][1] >= 1.9, "the script was stopped before the lock freed"
    assert live.stops.tokens == 0, "the deferred stop's token was not given back"
    assert out == [], "a stop that ran is not refused"


def test_a_deferred_stop_with_no_script_running_is_said_to_its_page():
    global t0
    lock = threading.Lock()
    lock.acquire()
    out: list = []
    live, calls = _live(lock, running=False, out=out)
    t0 = time.monotonic()
    timer = threading.Timer(0.3, lock.release)
    timer.start()
    scriptverb.stop_script(live, page=1, msg={"type": "stopScript"})
    timer.join()
    end = time.monotonic() + 3
    while live.stops.tokens != 0 and time.monotonic() < end:
        time.sleep(0.01)
    assert any(f.get("type") == "error" and "no script is running" in f.get("message", "") for f in out), out
    assert live.stops.tokens == 0
