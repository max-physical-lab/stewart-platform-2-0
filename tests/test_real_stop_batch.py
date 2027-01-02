"""The Stops of the served machine (hwc.serve.control.stops StopQueue, host/served/reallive.py `command`): each kind runs at once on a
thread of its own; a Stop of a kind already waiting or running joins that call and gets its outcome; a Stop of another kind is never
dropped behind it (the E-stop beside a script's Stop). Every page that sent a Stop is answered exactly once. The realcmd run is a recorder
(or a silent link, which waits REPLY_TIMEOUT per power action), so the batching and the admission are the real ones."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

from host.contract.verbtable import VERBS as verbs
from tests.livestub import double_live, session_stub
from tests.waiting import Budget
from host.base.linkvocab import REPLY_TIMEOUT
from host.served import reallive
from host.session import powerverb
from hwc.serve.control.stops import StopQueue
from hwc.serve.inbox import Inbox
from tests.livestub import LeaseStub

HANG_GUARD_S = (
    60 * REPLY_TIMEOUT
)  # a stuck queue, not a speed claim: 30 s of awake wall time (tests/waiting.py), 15 times the two silent runs the batch needs
STOP_SCRIPT = {"type": "stopScript"}
POWER_STOP = {"type": "power", "action": "stop"}


def _live(monkeypatch, refuse: dict | None = None, silent: float = 0.0, gate: threading.Event | None = None):
    """A RealLive with the Stop path and the command path only. `refuse`: (type, action) -> words; `silent`: each run waits this long (a
    silent link); `gate`: the first run waits for it. Returns (live, ran, said): `ran` the messages run, `said` the answers to pages."""
    ran: list = []
    said: list = []
    refuse = refuse or {}
    lock = threading.Lock()

    def fake_run(live, page, msg):
        if gate is not None and not ran:
            gate.wait(5)
        if silent and msg["type"] == "power":  # (a silent G474 answers no power action; a script Stop is not slowed)
            time.sleep(silent)
        with lock:
            ran.append((page, msg["type"], msg.get("action")))
        key = (msg["type"], msg.get("action"))
        if key in refuse:
            raise reallive.LinkError(refuse[key]) if key == ("power", "stop") and silent else ValueError(refuse[key])

    monkeypatch.setattr(reallive.realcmd, "run", fake_run)
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live, msg, page: True)
    monkeypatch.setattr(
        reallive.realcmd,
        "refused",
        lambda msg, why, page, code=None: {"type": "refused", "to": page, "re": msg["type"], "message": why},
    )
    live: Any = double_live(
        said.append, body={"_guarded": lambda self, fn, name: fn}
    )  # (the constructor's own queue, Stop counts and events)
    live.policy = verbs.policy_for("real")
    live.inbox = Inbox(live.policy)
    live.lease = LeaseStub(holder=None, clock=lambda: 0.0, last=0.0)
    live.crank = None
    return live, ran, said


def _drain(live, timeout: float = 5.0) -> None:
    """Waits until the stop calls have all run (the stop thread ends when nothing waits)."""
    budget = Budget(timeout)
    while not budget.out() and live.stops.queue.busy:
        time.sleep(0.005)


def test_a_power_stop_behind_a_script_stop_runs_too(monkeypatch):
    live, ran, said = _live(monkeypatch, refuse={("stopScript", None): "Stop: no script is running"})
    live.stops.queue.submit(("stopScript", None), 1, STOP_SCRIPT)
    live.stops.queue.submit(("power", "stop"), 2, POWER_STOP)
    _drain(live)
    assert [r[1:] for r in ran] == [("stopScript", None), ("power", "stop")], "the E-stop is never the one dropped"
    assert said == [{"type": "refused", "to": 1, "re": "stopScript", "message": "Stop: no script is running"}]


def test_a_script_stop_behind_a_power_stop_runs_too(monkeypatch):
    live, ran, said = _live(monkeypatch)
    live.stops.queue.submit(("power", "stop"), 2, POWER_STOP)
    live.stops.queue.submit(("stopScript", None), 1, STOP_SCRIPT)
    _drain(live)
    assert [r[1:] for r in ran] == [("power", "stop"), ("stopScript", None)] and said == []


def test_a_refusal_of_a_power_stop_is_said_to_every_page_that_sent_one(monkeypatch):
    gate = threading.Event()
    live, ran, said = _live(monkeypatch, refuse={("power", "stop"): "the G474 did not answer"}, gate=gate)
    live.stops.queue.submit(("power", "stop"), 1, POWER_STOP)
    live.stops.queue.submit(("power", "stop"), 2, POWER_STOP)  # joins the waiting call
    live.stops.queue.submit(("power", "stop"), 3, POWER_STOP)
    gate.set()
    _drain(live)
    assert len(ran) == 2, "one running (page 1), one waiting for pages 2 and 3: at most one waiting call per kind"
    assert sorted(m["to"] for m in said) == [1, 2, 3]
    assert {m["message"] for m in said} == {"the G474 did not answer"}


def test_a_stop_that_lands_while_a_stop_of_its_kind_runs_gets_a_call_of_its_own():
    """The sequence the reviewer found: stop A runs its check (nothing moving), a drive starts after that check, then stop B arrives.
    B must not join A (A's outcome would answer B while the drive keeps moving): B's own call runs after A and stops the drive."""
    state = {"moving": False}
    calls: list[int] = []
    a_checked = threading.Event()
    lock = threading.Lock()

    def run(msg):
        with lock:
            n = len(calls)
            calls.append(n)
        if n == 0:  # A: its check passes (nothing moves), then the G474 is slow
            a_checked.set()
            time.sleep(0.3)
        elif state["moving"]:  # B: stops what is moving now
            state["moving"] = False
        return None

    q = StopQueue(
        run=run, answer=lambda p, m, why: None, start=lambda fn: threading.Thread(target=fn, daemon=True).start()
    )
    q.submit(("power", "stop"), 1, POWER_STOP)
    assert a_checked.wait(2)
    state["moving"] = True  # a drive is admitted after A's check
    q.submit(("power", "stop"), 2, POWER_STOP)
    budget = Budget(5)
    while not budget.out() and q.busy:
        time.sleep(0.005)
    assert len(calls) == 2, "B has its own call"
    assert state["moving"] is False, "B's call ran after the drive started and stopped it"


def test_a_start_admitted_after_a_power_stop_is_held_by_its_trailing_hold():
    """Pinned on purpose (conservative): powerverb's `finally: live.hold()` runs after the stop's G474 reply (up to REPLY_TIMEOUT), so a
    start admitted after the stop is still held by it. The stop does not void the start; the trailing hold does."""
    state = {"mode": "idle"}
    started = threading.Event()

    def run(msg):
        started.set()
        time.sleep(REPLY_TIMEOUT / 2)  # the G474's reply
        state["mode"] = "hold"  # live.hold(), the trailing hold
        return None

    q = StopQueue(
        run=run, answer=lambda p, m, why: None, start=lambda fn: threading.Thread(target=fn, daemon=True).start()
    )
    q.submit(("power", "stop"), 1, POWER_STOP)
    assert started.wait(2)
    state["mode"] = "move"  # admitted after the stop: not refused by it
    budget = Budget(5)
    while not budget.out() and q.busy:
        time.sleep(0.005)
    assert state["mode"] == "hold"


def test_a_flood_of_stops_on_a_silent_link_is_answered_within_two_reply_timeouts(monkeypatch):
    """100 power stops at once with a link that never answers: at most one call waits and one runs, so all 100 pages are answered after two
    silent runs, two REPLY_TIMEOUT by construction (the old batch ran each in turn: 100 runs, 50 s). The claim is the count of silent runs
    (each costs the fake link's REPLY_TIMEOUT), not a wall time: a loaded computer stretches the clock, never the number of runs (#378, #411:
    1.38-1.44 s against a 1.3 s bound on felix)."""
    live, ran, said = _live(monkeypatch, refuse={("power", "stop"): "the G474 did not answer"}, silent=REPLY_TIMEOUT)
    for page in range(1, 101):
        assert live.command(POWER_STOP, page) is True
    _drain(live, timeout=HANG_GUARD_S)
    assert not live.stops.queue.busy, (
        "the flood was answered inside the hang guard (the old batch ran 100 silent calls in turn)"
    )
    assert sorted(m["to"] for m in said) == list(range(1, 101)), "every page got its answer"
    assert len(ran) <= 2, f"{len(ran)} silent runs for 100 stops: at most one running and one waiting"


def test_a_stop_commanded_while_a_call_runs_waits_for_it_and_both_run(monkeypatch):
    live, ran, said = _live(monkeypatch, refuse={("stopScript", None): "Stop: no script is running"}, silent=0.2)
    live.stops.queue.submit(("power", "stop"), 1, POWER_STOP)
    time.sleep(0.05)  # the power call is running
    live.stops.queue.submit(("stopScript", None), 2, STOP_SCRIPT)
    _drain(live)
    assert [r[1:] for r in ran] == [("power", "stop"), ("stopScript", None)]
    assert said == [{"type": "refused", "to": 2, "re": "stopScript", "message": "Stop: no script is running"}]


def test_a_stop_the_inbox_drops_at_its_cap_is_answered_once_by_its_own_call(monkeypatch):
    """The flood's dropped stopScript runs on its own call and answers its page once; the inbox never says 'dropped' to a Stop too."""
    live, ran, said = _live(monkeypatch, refuse={("stopScript", None): "Stop: no script is running"})
    live.inbox.put(2, {"type": "move", "target": [0.0] * 6})  # queued drives
    monkeypatch.setattr(live.inbox, "put", lambda page, msg: [(page, msg, "dropped: the host is behind")])
    live.command(STOP_SCRIPT, 1)
    _drain(live)
    assert said == [{"type": "refused", "to": 1, "re": "stopScript", "message": "Stop: no script is running"}]
    assert [r[1:] for r in ran] == [("stopScript", None)]


def test_a_stop_now_message_in_the_urgent_queue_runs_exactly_once(monkeypatch):
    """The command thread pops the Stop that `command` queued (urgent: the inbox serves it first) and skips it: its own call ran it."""
    live, ran, said = _live(monkeypatch)
    live.command(POWER_STOP, 1)  # queued (urgent) and its call runs at once
    assert not live.inbox.empty()
    t = threading.Thread(target=live.commands_body, daemon=True)
    t.start()
    budget = Budget(5)
    while not budget.out() and not (live.inbox.empty() and not live.stops.queue.busy):
        time.sleep(0.01)
    live.stop_loops()
    t.join(2)
    assert [r[1:] for r in ran] == [("power", "stop")], "run once: by its call, not again by the command thread"


def test_a_stop_whose_run_raises_is_answered_and_the_queue_goes_on():
    """A run that raises (a bug, not a refusal) is that call's refusal to its pages; the next Stop still runs (the queue's thread ends
    with nothing left busy)."""
    calls: list = []
    answered: list = []

    def run(msg):
        calls.append(msg)
        if len(calls) == 1:
            raise RuntimeError("a bug in the run")
        return None

    q = StopQueue(
        run=run,
        answer=lambda p, m, why: answered.append((p, why)),
        start=lambda fn: threading.Thread(target=fn, daemon=True).start(),
    )
    q.submit(("power", "stop"), 1, POWER_STOP)
    budget = Budget(2)
    while not budget.out() and q.busy:
        time.sleep(0.005)
    q.submit(("power", "stop"), 2, POWER_STOP)
    budget = Budget(2)
    while not budget.out() and (q.busy or len(calls) < 2):
        time.sleep(0.005)
    assert len(calls) == 2, "the next Stop ran"
    assert answered == [(1, "RuntimeError: a bug in the run")]


def test_a_flood_then_an_e_stop_is_answered_within_the_flood_bound(monkeypatch):
    """100 power stops on a silent link, then a script Stop: the script Stop is not queued behind the flood's whole batch: it runs after at
    most the flood's one waiting and one running call (two REPLY_TIMEOUT, the E-stop latency), counted in runs, not wall seconds (#378, #411)."""
    live, ran, said = _live(monkeypatch, refuse={("power", "stop"): "the G474 did not answer"}, silent=REPLY_TIMEOUT)
    for page in range(1, 101):
        live.command(POWER_STOP, page)
    live.command(STOP_SCRIPT, 500)
    budget = Budget(HANG_GUARD_S)
    while not budget.out() and not any(r[1] == "stopScript" for r in ran):
        time.sleep(0.01)
    with_it = [r[1] for r in ran]
    assert "stopScript" in with_it, "the script Stop ran inside the hang guard"
    assert with_it.index("stopScript") <= 2, (
        f"{with_it.index('stopScript')} power runs finished before the script Stop: at most the flood's running and waiting call"
    )
    _drain(live, timeout=HANG_GUARD_S)
    assert sorted(m["to"] for m in said if m.get("re") == "power") == list(range(1, 101)), "every flood page answered"


class _HookLock:
    """Wraps the queue's lock: the first release that finds the batch over (no call waiting, busy cleared: the thread is returning)
    runs `hook` right after the lock is let go, the moment a submit can slip in before that thread ends."""

    def __init__(self, owner: StopQueue, hook):
        self.inner, self.owner, self.hook = threading.Lock(), owner, hook

    def __enter__(self):
        self.inner.acquire()
        return self

    def __exit__(self, *_):
        self.inner.release()
        if self.hook is not None and not self.owner.busy and self.owner.waiting == 0:
            hook, self.hook = self.hook, None
            hook()


def test_a_submit_racing_a_returning_loop_never_runs_a_second_loop_beside_the_first():
    """Deterministic interleaving: a submit lands right after the loop decided to return. The batch must stay one thread at a time:
    peak concurrent runs == 1 (the old finally re-spawned a loop there, and the two ran at once)."""
    active, peak, mu = [0], [0], threading.Lock()
    gate = threading.Event()

    def run(msg):
        with mu:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        if msg["k"] == "A":
            gate.wait(2.0)  # A holds its thread until the test has looked
        with mu:
            active[0] -= 1
        return None

    spawned: list[threading.Thread] = []

    def start(fn):
        t = threading.Thread(target=fn, daemon=True)
        spawned.append(t)
        t.start()

    class _Hooked(StopQueue):  # the queue whose lock fires the hook (a subclass: its own lock, set at its construction)
        def __init__(self) -> None:
            super().__init__(run, lambda p, m, w: None, start)
            self._lock = _HookLock(
                self, lambda: (self.submit("A", None, {"k": "A"}), self.submit("B", None, {"k": "B"}))
            )

    q: Any = _Hooked()
    q.submit("P", None, {"k": "P"})
    time.sleep(0.4)  # A is running (blocked); B must wait behind it, not run beside it
    observed = peak[0]
    gate.set()
    for t in spawned:
        t.join(2.0)
    assert observed == 1, f"two StopQueue loops ran calls at once (peak {observed})"
    assert peak[0] == 1


def test_a_stop_does_not_wait_behind_a_motor_off_that_is_writing_the_last_pose(monkeypatch):
    """`power motor off` holds the command thread while the keeper waits for the drives to rest and writes the pose (Keeper.flush, up to
    FLUSH_WAIT_S, #907): the E-stop and the Script Stop run on their own threads and reach the G474 meanwhile."""
    entered, written, returned = threading.Event(), threading.Event(), threading.Event()
    sent: list = []
    flush = lambda: (
        entered.set(),
        written.wait(4 * HANG_GUARD_S),
        returned.set(),
    )  # (a write that outlasts every wait below)
    session = session_stub(
        keeper=SimpleNamespace(flush=flush),
        drive_power=lambda action, leg=None: sent.append(action),
        machine=SimpleNamespace(motor_power=lambda level: SimpleNamespace(on=False, ms=0, dwell_ms=0)),
    )
    quiet = lambda self, *a, **k: None  # (the platform hold has its own tests)
    live: Any = double_live(
        lambda msg: None,
        body={"_guarded": lambda self, fn, name: fn, "hold": quiet, "hold_locked": quiet, "hold_after": quiet},
        session=session,
    )
    live.policy = verbs.policy_for("real")
    live.inbox = Inbox(live.policy)
    live.lease = LeaseStub(holder=None, clock=lambda: 0.0, last=0.0)
    live.crank = None
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live, msg, page: True)
    monkeypatch.setattr(
        reallive.realcmd,
        "run",
        lambda live, page, msg: powerverb.power(live, msg) if msg["type"] == "power" else sent.append(msg["type"]),
    )
    commands = threading.Thread(target=live.commands_body, daemon=True)
    commands.start()
    try:
        live.command({"type": "power", "action": "motor", "state": "off"}, 1)
        assert entered.wait(HANG_GUARD_S), "the command thread never reached the write"
        live.command(dict(POWER_STOP), 2)
        live.command(dict(STOP_SCRIPT), 3)
        budget = Budget(HANG_GUARD_S)
        while not budget.out() and not {"stop", "stopScript"} <= set(sent):
            time.sleep(0.005)
        assert {"stop", "stopScript"} <= set(sent) and not returned.is_set(), (
            sent
        )  # (both reached the G474 with the write still going)
    finally:
        written.set()
        live.stop_loops()
        commands.join(HANG_GUARD_S)
