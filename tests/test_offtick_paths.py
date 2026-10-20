"""catching/offtick.py's result paths on a stub (no plant, no worker process): model waits for its round trip; late
past due, stale on a re-arm or a key the tick thread replaced (but not on its own take-over of the
pending plan, which it then does itself), busy while one is out; pickled without its pipe; the worker's error raised with its traceback."""

import pickle
from collections import deque
from types import SimpleNamespace

import pytest

from catching.offtick import OffTick, offtick
from catching.offwire import Wire, WorkerError, reply


class Conn:
    def __init__(self):
        self.q: list = []
        self.sent: list = []

    def poll(self, timeout=0.0):
        return bool(self.q)

    def recv(self):
        return self.q.pop(0)

    def send(self, m):
        self.sent.append(m)


class Stub(OffTick):
    pending: tuple | None

    def __init__(self, mode: str):
        self.spec = SimpleNamespace(plan_delay=0.01)
        self.stats = {"plan_s": deque(), "plans": 0, "failed": 0, "jumps": 0, "late": 0, "stale": 0, "busy": 0,
                      "rtt_s": deque(), "step_s": deque(), "step_t": deque()}
        self.path, self.events, self.pending, self.zb = ("path0",), ["ev0"], None, (1.0, 2.0)
        self._off = {"mode": mode, "out": None, "gen": 0, "waited": 0.0, "conn": Conn(), "wire": Wire(True),
                     "reset": False}

    def out(self, changed: dict, at=0.0, rtt=0.004, back=True, st=None):
        """A call made at `at` whose worker changed `changed` (the state as it stands now its refs)."""
        msg = (Wire(False).dumps(changed), 0.002, st or {"plans": 1, "failed": 0, "jumps": 0})
        o = {"due": at + 0.01, "refs": dict(self.__dict__), "gen": self._off["gen"], "t0": 0.0, "at": at}
        if back:
            o.update(msg=msg, rtt=rtt)
        else:
            self._off["conn"].q.append(msg)
        self._off["out"] = o


def test_model_applies_after_the_round_trip_and_late_past_due():
    s = Stub("model")
    s.out({"zb": (3.0, 4.0)})
    s._take(0.002)
    assert s.zb == (1.0, 2.0) and s._off["out"] is not None  # not back yet on the plant's clock
    s._take(0.005)
    assert s.zb == (3.0, 4.0) and s.stats["plans"] == 1 and s._off["out"] is None
    s.out({"zb": (5.0, 6.0)}, rtt=0.02)  # back after its due
    s._take(0.021)
    assert s.zb == (3.0, 4.0) and s.stats["late"] == 1


def test_stale_on_a_rearm_or_a_replaced_key():
    s = Stub("model")
    s.out({"zb": (3.0, 4.0)})
    s._off["gen"] += 1  # re-armed or handed off since the call
    s._take(0.005)
    assert s.zb == (1.0, 2.0) and s.stats["stale"] == 1
    s.out({"zb": (3.0, 4.0)})
    s.zb = (9.0, 9.0)  # the tick thread replaced it
    s._take(0.005)
    assert s.zb == (9.0, 9.0) and s.stats["stale"] == 2


def test_a_pending_plan_taken_over_here_or_by_the_tick_is_not_stale():
    s = Stub("model")
    old = (0.004, ("path1",), ["ev1"])
    s.pending = old
    s.out({"pending": (0.01, ("path2",), ["ev2"])})
    s._take(0.005)  # not taken over yet: the result takes it over first
    assert s.path is old[1] and s.events is old[2] and s.pending == (0.01, ("path2",), ["ev2"]) and s.stats["stale"] == 0
    s.pending = old
    s.out({"pending": (0.01, ("path3",), ["ev3"])})
    _, s.path, s.events = old  # the tick took it over meanwhile (Catch._next at its t_in)
    s.pending = None
    s._take(0.005)
    assert s.pending == (0.01, ("path3",), ["ev3"]) and s.stats["stale"] == 0


def test_a_call_while_one_is_out_is_busy():
    s = Stub("model")
    s.out({"zb": (3.0, 4.0)})
    s._call("_plan", 0.001, 0.011, (0.001,))  # the first is back on the plant's clock at 0.004: still out
    assert s.stats["busy"] == 1 and not s._off["conn"].sent
    s._take(0.004)
    assert s.zb == (3.0, 4.0) and s._off["out"] is None


def test_pickled_without_its_pipe_and_its_class_by_name():
    s = Stub("model")
    s.out({"zb": (3.0, 4.0)})
    t = pickle.loads(pickle.dumps(s))  # (the live session's snapshot: host/snapshot.py)
    assert t._off["conn"] is None and s._off["conn"] is not None and t._off["out"]["msg"] == s._off["out"]["msg"]
    from catching.steer import SteerCatch
    cls = offtick(SteerCatch)
    assert offtick(SteerCatch) is cls and pickle.loads(pickle.dumps(cls)) is cls


def test_the_workers_error_is_raised_with_its_traceback():
    c = Conn()
    c.q.append(("error", "Traceback ...\nValueError: boom"))
    with pytest.raises(WorkerError, match="boom"):
        reply(c, 0.0)
    with pytest.raises(WorkerError, match="no answer"):
        reply(Conn(), 0.0)
