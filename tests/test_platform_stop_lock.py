"""Round 10 B1: a platform power Stop does not wait for the runner's lock before the machine is told. The G474 stop goes first (drive_power
takes no lock for a Stop: powerrules never refuses one), then the trailing hold runs under the runner's lock with a bounded wait (STOP_WAIT_S);
a busy lock hands the hold to a thread and the Stop's token is held until the hold is applied."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from host.session import powerverb
from tests.livestub import live_stub, stops_for


def _platform(lock: threading.Lock, log: list, t0: float):
    def drive_power(action, leg=None):
        log.append(("machine", action, round(time.monotonic() - t0, 3)))

    def hold_locked(why, stopped):
        log.append(("hold_locked", stopped, round(time.monotonic() - t0, 3)))
        return None

    session = SimpleNamespace(drive_power=drive_power, runner=SimpleNamespace(lock=lock), machine=None)
    live = live_stub(rig_kind="platform", crank=None, session=session, hold_locked=hold_locked,
                     hold_after=lambda end, why, keep: log.append(("hold_after",)), hold=lambda **k: (lock.acquire(), lock.release(), log.append(("hold", k))),  # (the real hold waits for the runner's lock)
                     _guarded=lambda fn, name: fn)
    live.stops = stops_for(live)
    live.stops.tokens = 1  # the Stop's own token (admitted by RealLive.command, given back by its run)
    return live


def test_the_machine_is_told_before_the_runner_lock_is_waited_for():
    lock = threading.Lock()
    lock.acquire()  # a drive's install (or a zero) holds the runner's lock for 2 s
    log: list = []
    t0 = time.monotonic()
    live = _platform(lock, log, t0)
    done = threading.Timer(2.0, lock.release)
    done.start()
    powerverb.power(live, {"type": "power", "action": "stop"})
    returned = round(time.monotonic() - t0, 3)
    assert log[0] == ("machine", "stop", log[0][2]) and log[0][2] < 0.05, f"the G474 stop went late: {log}"
    assert returned < 0.5, f"the Stop's verb waited {returned} s for the runner's lock"
    assert live.stops.tokens == 2, "the hand-off thread's token is not held while the hold waits for the lock"
    done.join()
    end = time.monotonic() + 3
    while live.stops.tokens != 1 and time.monotonic() < end:
        time.sleep(0.01)
    assert ("hold", {"stopped": True}) in log, f"the Stop's hold did not run once the lock freed: {log}"
    assert live.stops.tokens == 1, "the hand-off token was not given back once the hold was applied"


def test_with_the_lock_free_the_hold_runs_at_once_under_it():
    lock = threading.Lock()
    log: list = []
    live = _platform(lock, log, time.monotonic())
    powerverb.power(live, {"type": "power", "action": "stop"})
    assert [e[0] for e in log] == ["machine", "hold_locked", "hold_after"], log
    assert log[1][1] is True, "the trailing hold is the Stop's (it freezes the trim)"
    assert live.stops.tokens == 1, "no hand-off token is taken when the lock is free"
