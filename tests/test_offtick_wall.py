"""catching/offtick.py "wall" (the real machine's plans off the tick) on a stub worker that answers 30 ms after a call (no
plant, no process): the call returns at once, the answer is applied at the first tick that finds it in (before its due),
late past due, stale across a re-arm, and a dead or failing worker is a lost plan, never an exception in the tick.
And catching/offasync.py: a call on the "calls" worker that never blocks the tick."""

import time
from collections import deque
from types import SimpleNamespace

import catching.offasync
import catching.offtick
from catching.offasync import Pending, call_async
from catching.offwire import _CALLS, Wire
from tests.test_offtick_paths import Stub

DELAY = 0.03  # s, the stub worker's answer


class SlowConn:
    """A worker's pipe whose answer is in DELAY s of wall time after the call."""

    def __init__(self, answer=None, dead=False):
        self.answer, self.dead, self.sent, self.at = answer, dead, [], None

    def send(self, m):
        self.sent.append(m)
        self.at = time.perf_counter()

    def poll(self, timeout=0.0):
        if self.dead:
            raise EOFError
        return self.at is not None and time.perf_counter() >= self.at + DELAY

    def recv(self):
        self.at = None
        return self.answer


class Wall(Stub):
    _base = object  # (what the worker would plan with: the stub's conn takes anything)

    def __init__(self, changed=None, dead=False, answer=None):
        super().__init__("wall")
        self.spec = SimpleNamespace(plan_delay=0.05)
        self.flight = SimpleNamespace(x=None, bounces=0, resets=0)
        msg = (Wire(False).dumps(changed or {"zb": (3.0, 4.0)}), 0.002, {"plans": 1, "failed": 0, "jumps": 0})
        self._off["conn"] = SlowConn(answer or msg, dead)
        self.stats["plan_s"] = deque()


def calling(s, monkeypatch, now=0.0):
    monkeypatch.setattr(catching.offtick, "worker", lambda: s._off["conn"])
    s._plan(now)


def arrived(s) -> None:
    time.sleep(DELAY + 0.01)


def test_call_returns_in_under_1ms(monkeypatch):
    times = []
    for _ in range(20):
        s = Wall()
        monkeypatch.setattr(catching.offtick, "worker", lambda s=s: s._off["conn"])
        t0 = time.perf_counter()
        s._plan(0.0)
        times.append(time.perf_counter() - t0)
        assert s._off["out"] is not None and s._off["out"]["msg"] is None and s._off["waited"] == 0.0
    assert min(times) < 1e-3, times  # (the min: a loaded machine's scheduler is not the call's cost)


def test_result_applied_at_first_take_before_due(monkeypatch):
    s = Wall()
    calling(s, monkeypatch)
    s._take(0.001)  # not in yet: nothing, nothing lost
    assert s.zb == (1.0, 2.0) and s._off["out"] is not None and not s.stats.get("lost")
    arrived(s)
    s._take(0.002)  # the first tick that finds it in, on the plant's clock before its due (0.05)
    assert s.zb == (3.0, 4.0) and s._off["out"] is None and s.stats["plans"] == 1 and len(s.stats["rtt_s"]) == 1
    assert s.stats["rtt_s"][0] >= DELAY


def test_arrival_after_due_counted_late_not_applied(monkeypatch):
    s = Wall()
    calling(s, monkeypatch)
    arrived(s)
    s._take(0.06)  # in, but its plan was due at 0.05
    assert s.zb == (1.0, 2.0) and s.stats["late"] == 1 and s.stats["lost"] == {"_plan": 1} and s._off["out"] is None


def test_rearm_between_call_and_arrival_counted_stale(monkeypatch):
    s = Wall()
    calling(s, monkeypatch)
    s._off["gen"] += 1  # re-armed (OffTick._rearm) while it was out
    arrived(s)
    s._take(0.01)
    assert s.zb == (1.0, 2.0) and s.stats["stale"] == 1 and s._off["out"] is None


def test_killed_worker_is_lost_dead_no_exception(monkeypatch):
    s = Wall(dead=True)
    calling(s, monkeypatch)
    s._take(0.01)  # the pipe raises EOFError: no exception here
    assert s.stats["lost"] == {"dead": 1} and s._off["out"] is None and s.zb == (1.0, 2.0)
    s = Wall(answer=("error", "Traceback ...\nValueError: boom"))
    calling(s, monkeypatch)
    arrived(s)
    s._take(0.01)
    assert s.stats["lost"] == {"error": 1} and s._off["out"] is None
    s = Wall()
    s._off["conn"] = None  # a pickled session's (catching/offtick.py __getstate__)
    s._off["out"] = {"due": 1.0, "refs": {}, "gen": 0, "t0": 0.0, "at": 0.0, "msg": None, "kind": "_plan"}
    s._take(0.01)
    assert s.stats["lost"] == {"dead": 1}


def test_call_async_never_blocks_and_holds_the_pipe(monkeypatch):
    conn = SlowConn(answer=(("kappa", "level", True), 0.004))
    monkeypatch.setattr(catching.offasync, "worker", lambda name: conn)
    t0 = time.perf_counter()
    p = call_async(max, (1, 2))
    assert isinstance(p, Pending) and time.perf_counter() - t0 < 0.01 and not p.ready()
    assert call_async(max, (1, 2)) is None  # its pipe is busy until the answer is taken
    arrived(conn)
    assert p.ready() and p.result() == (("kappa", "level", True), 0.004) and p.rtt is not None and p.rtt >= DELAY
    assert _CALLS.acquire(blocking=False)  # released with the answer
    _CALLS.release()
    dead = SlowConn(dead=True)
    monkeypatch.setattr(catching.offasync, "worker", lambda name: dead)
    q = call_async(max, (1, 2))
    assert q is not None and q.ready()  # a dead worker is an answer: result() raises, the caller counts it
    try:
        q.result()
        raise AssertionError("no WorkerError")
    except catching.offasync.WorkerError:
        pass
    assert not _CALLS.locked()
