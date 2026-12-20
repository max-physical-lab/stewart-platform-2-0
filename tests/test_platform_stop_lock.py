"""Round 10 B1: a platform power Stop does not wait for the runner's lock before the machine is told. The G474 stop goes first (drive_power
takes no lock for a Stop: powerrules never refuses one), then the trailing hold runs under the runner's lock with a bounded wait (STOP_WAIT_S);
a busy lock hands the hold to a thread and the Stop's token is held until the hold is applied.
Structure, not timing: the test holds and releases the lock, so each claim is an ordering of events."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from host.session import powerverb
from tests.livestub import live_stub, runner_stub, session_stub, snapshot_of, stops_for

WAIT = 10.0  # s: a bound on an event that must come (a hang fails here); never a pause a passing test waits out
HELD = 2.0  # s: a join that a held lock must outlast: the handed-off hold is still alive after it


def _platform(lock: threading.Lock, log: list):
    def drive_power(action, leg=None):
        log.append(("machine", action))

    def hold_locked(
        why, stopped, session=None, label="idle", spec=None
    ):  # (RealLive.hold_locked's signature: powerverb passes all of them)
        log.append(("hold_locked", stopped, session, spec, lock.locked()))
        return None

    session = session_stub(drive_power=drive_power, runner=runner_stub(lock=lock), machine=None)
    live = live_stub(
        session=session,
        spec=SimpleNamespace(kind="real"),
        hold_locked=hold_locked,
        hold_after=lambda end, why, session=None: log.append(("hold_after", session, lock.locked())),
        end=SimpleNamespace(guarded=lambda fn, name: fn),
    )
    live.snapshot = snapshot_of(live)
    live.stops = stops_for(live)
    live.stops.tokens = 1  # the Stop's own token (admitted by RealLive.command, given back by its run)
    return live


def _stop_on_its_own_thread(live) -> threading.Thread:
    """The power verb, run on a thread of its own: a verb that waited for the lock would stay alive, and this join would say so."""
    verb = threading.Thread(target=powerverb.power, args=(live, {"type": "power", "action": "stop"}), daemon=True)
    verb.start()
    verb.join(WAIT)
    assert not verb.is_alive(), "the Stop's verb is still waiting for the runner's lock"
    return verb


def test_the_machine_is_told_before_the_runner_lock_is_waited_for():
    lock = threading.Lock()
    lock.acquire()  # a drive's install (or a zero) holds the runner's lock
    log: list = []
    live = _platform(lock, log)
    before = set(threading.enumerate())
    _stop_on_its_own_thread(live)  # the verb returns with the lock still held
    assert log == [("machine", "stop")], f"the G474 stop went late, or the hold ran under the held lock: {log}"
    new = [t for t in threading.enumerate() if t not in before]
    assert len(new) == 1, f"expected one hand-off thread, found {new}"
    assert live.stops.tokens == 2, "the hand-off thread's token is not held while the hold waits for the lock"
    new[0].join(HELD)
    assert new[0].is_alive(), "the hold ran while the runner's lock was still held"
    lock.release()
    new[0].join(WAIT)
    assert not new[0].is_alive()
    assert log == [
        ("machine", "stop"),
        ("hold_locked", True, live.session, live.spec, True),
        ("hold_after", live.session, False),
    ], f"the Stop's hold did not run on the original session once the lock freed: {log}"
    assert live.stops.tokens == 1, "the hand-off token was not given back once the hold was applied"


def test_with_the_lock_free_the_hold_runs_at_once_under_it():
    lock = threading.Lock()
    log: list = []
    live = _platform(lock, log)
    powerverb.power(live, {"type": "power", "action": "stop"})
    assert [e[0] for e in log] == ["machine", "hold_locked", "hold_after"], log
    assert log[1][1] is True, "the trailing hold is the Stop's (it freezes the trim)"
    assert log[1][2:] == (live.session, live.spec, True), "the hold uses the captured session under its runner lock"
    assert log[2][1:] == (live.session, False), "the after step retains that session after releasing the runner lock"
    assert live.stops.tokens == 1, "no hand-off token is taken when the lock is free"
