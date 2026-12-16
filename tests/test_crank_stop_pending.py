"""A crank power Stop is pending from its admission until its state is applied (round 9 BLOCK 2; round 7 review f). A driving command admitted
meanwhile is refused and said: it would run before the stop. Nothing here sets the pending state by hand: each test admits the Stop through
the real `RealLive.command` path, and the Stop's own call (the StopQueue thread, powerverb.power) takes it from there."""

from __future__ import annotations

import threading
import time

import pytest

from host.cranklevel import rigverbs
from host.contract import verbs
from host.served import reallive
from host.served.realstops import StopQueue
from host.session import powerverb
from tests.livestub import double_live

STOP = {"type": "power", "action": "stop"}


def _drive_msg() -> dict:
    policy = verbs.policy_for("real")
    driving = sorted(t for t in policy.drives if t not in {v.type for v in verbs.rows() if v.stop_now})
    assert driving, "no driving verb type to probe with"
    return {"type": driving[0]}


class _Eng:
    """The crank engine as powerverb uses it: a lock, a settle that does nothing, and a request_stop that may park on a gate (the G474's
    reply, slow) so the Stop stays pending while the test probes it."""

    def __init__(self, gates: list[threading.Event] | None = None):
        self.lock = threading.RLock()
        self.ramp_deg = None
        self.settle_error = None
        self.log = lambda *a, **k: None
        self.gates = list(gates or [])
        self.entered = [threading.Event() for _ in self.gates]
        self.stops = 0
        self.applied: list[str] = []  # the G474 actions the engine applied (rigverbs.crank_power)

    def request_stop(self, why: str) -> None:
        if self.gates:
            i = self.stops
            self.entered[i].set()
            self.gates[i].wait(5)
        self.stops += 1

    def settle_trim(self) -> bool:
        return False

    def settle_refusal(self) -> None:
        return None


def _live(monkeypatch, eng: _Eng, start=None):
    """A RealLive built by its constructor, with the real command, the real StopQueue (its thread unless `start` says otherwise) and the real
    powerverb.power; only the rig and the crank's G474 action are stubs."""
    said: list = []
    live = double_live(said.append, body={"_guarded": lambda self, fn, name: fn})
    live.policy = verbs.policy_for("real")
    live.inbox = reallive.Inbox(live.policy)
    live.crank, live.rig_kind = eng, "crank-level"
    live.vision = None
    live.stops.queue = StopQueue(
        run=live.stops.run_stop,
        answer=lambda p, m, why: said.append({"to": p, "why": why}),
        start=start or (lambda fn: threading.Thread(target=fn, daemon=True).start()),
    )
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live_, msg, page: True)
    monkeypatch.setattr(reallive.realcmd, "run", lambda live_, page, msg: powerverb.power(live_, msg))
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None, epoch=None: e.applied.append(action))
    return live, said


def test_a_drive_admitted_after_a_crank_stop_is_refused_before_the_stop_runs(monkeypatch):
    """The window of BLOCK 2: the Stop is admitted (its epoch bumped) and its call is not yet running. The drive is refused by the admission
    itself, not by a flag the Stop's handler sets later."""
    live, said = _live(monkeypatch, _Eng(), start=lambda fn: None)  # the Stop is queued; no thread runs it yet
    assert live.command(dict(STOP), page=1) is True
    drive = _drive_msg()
    assert live.command(drive, page=2) is False, "a drive admitted after a crank Stop (not yet applied) was accepted"
    assert "still being applied" in str(said[-1]), said


def test_the_pending_stop_refuses_drives_until_its_state_is_applied(monkeypatch):
    gate = threading.Event()
    eng = _Eng([gate])
    live, said = _live(monkeypatch, eng)
    assert live.command(dict(STOP), page=1) is True
    assert eng.entered[0].wait(5), "the Stop never reached the G474"
    drive = _drive_msg()
    assert live.command(drive, page=2) is False, "a drive was accepted while the Stop waited for the G474"
    gate.set()
    for _ in range(500):  # the Stop's call ends (its token given back): drives are admitted again
        if eng.stops == 1 and not live.stops.pending():
            break
        time.sleep(0.01)
    assert live.stops.pending() is False, "the Stop's admission was never given back"
    assert live.command(drive, page=2) is True, "a drive after the applied Stop was refused"


def test_two_crank_stops_keep_the_drives_refused_until_both_are_applied(monkeypatch):
    """The second Stop is admitted while the first runs: it waits as a call of its own, so the first one's end does not let drives in."""
    gates = [threading.Event(), threading.Event()]
    eng = _Eng(gates)
    live, _ = _live(monkeypatch, eng)
    assert live.command(dict(STOP), page=1) is True
    assert eng.entered[0].wait(5)
    assert live.command(dict(STOP), page=2) is True  # its own waiting call (the first is running, not waiting)
    drive = _drive_msg()
    gates[0].set()
    assert eng.entered[1].wait(5), "the second Stop did not start after the first"
    assert live.command(drive, page=3) is False, (
        "the first Stop's end let a drive in while the second Stop was still pending"
    )
    gates[1].set()
    for _ in range(500):
        if not live.stops.pending():
            break
        time.sleep(0.01)
    assert live.command(drive, page=3) is True


def test_a_joined_stop_gives_its_token_back_at_once(monkeypatch):
    """A second Stop that joins the waiting call of its kind is answered by that one call: its own token goes back at once, so the one run
    of the call leaves nothing pending (a token left behind would refuse drives for good)."""
    live, _ = _live(
        monkeypatch, _Eng(), start=lambda fn: None
    )  # nothing runs: the first Stop waits, the second joins it
    assert live.command(dict(STOP), page=1) is True
    assert live.command(dict(STOP), page=2) is True
    live.stops.queue.run_here()  # the waiting call runs (here, on this thread): one run, one give-back
    assert live.stops.pending() is False, "a joined Stop's token was never given back"
    assert live.command(_drive_msg(), page=3) is True


@pytest.mark.timing  # a latency claim: the Stop returns within its bound while the engine lock is held (a speed; oscar's clock)
def test_a_busy_lock_stop_is_pending_until_its_thread_applies_it_and_returns_bounded(monkeypatch):
    """Round 7 review (d): the power Stop returns after the G474's answer and the lock wait (STOP_WAIT_S), never after the zero that holds the
    lock; its state is applied by the thread it hands to, and the pending state lasts until that thread has applied it."""
    eng = _Eng()
    sent: list[float] = []
    eng.request_stop = lambda why: sent.append(time.monotonic()) or time.sleep(0.3)  # the G474's answer, slow
    live, _ = _live(monkeypatch, eng)
    held, release = threading.Event(), threading.Event()

    def zero():
        with eng.lock:
            held.set()
            release.wait(5)

    threading.Thread(target=zero, daemon=True).start()
    assert held.wait(5)
    t0 = time.monotonic()
    powerverb.power(live, dict(STOP))
    elapsed = time.monotonic() - t0
    assert sent and sent[0] - t0 < 0.1, "the G474 was not told at once"
    assert elapsed < 0.3 + powerverb.STOP_WAIT_S + 0.3, (
        f"the power Stop returned after {elapsed:.2f} s: not bounded by the reply and the wait"
    )
    assert live.stops.pending() is True, "a Stop waiting for the lock is not pending until it is applied"
    release.set()
    for t in threading.enumerate():
        if t.name == "crank-stop-state":
            t.join(5)
    assert live.stops.pending() is False, "the waiting Stop's thread did not give its pending state back"
    assert eng.applied == ["stop"], "the waiting Stop was not applied"


def test_a_busy_lock_stop_whose_zero_is_not_saved_is_said_to_every_page(monkeypatch):
    """Round 9 BLOCK 3: the verb returned before the state was applied (the zero held the lock), so the refusal of an unsaved zero is said by
    the thread that applies it, to every page; the fast path says it as the verb's refusal (pinned by test_settle_failure)."""
    eng = _Eng()

    def refuse():
        raise ValueError("Stop: the machine is stopped, but the trim's zero was not saved (disk full)")

    eng.settle_refusal = refuse
    live, said = _live(monkeypatch, eng)
    held, release = threading.Event(), threading.Event()

    def zero():
        with eng.lock:
            held.set()
            release.wait(5)

    threading.Thread(target=zero, daemon=True).start()
    assert held.wait(5)
    powerverb.power(live, dict(STOP))  # the busy path: returns, the state is applied on the thread
    release.set()
    for t in threading.enumerate():
        if t.name == "crank-stop-state":
            t.join(5)
    assert any(m.get("type") == "error" and "was not saved" in m.get("message", "") for m in said), (
        "the busy-lock Stop's unsaved zero was never said (a silent normal completion)"
    )


def test_a_stop_thread_that_does_not_start_gives_its_token_back_and_the_verb_is_refused(monkeypatch):
    """Round 9 nit 8: a busy-lock Stop whose thread cannot start applies nothing: its pending token goes back at once (the Stop is not pending
    for good) and the error is the verb's refusal, not swallowed."""
    eng = _Eng()
    live, _ = _live(monkeypatch, eng)
    held, release = threading.Event(), threading.Event()

    def zero():
        with eng.lock:
            held.set()
            release.wait(5)

    threading.Thread(target=zero, daemon=True).start()
    assert held.wait(5)

    class NoStart:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(powerverb.threading, "Thread", NoStart)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        powerverb.power(live, dict(STOP))
    assert live.stops.pending() is False, "a Stop whose thread never started stays pending"
    release.set()
