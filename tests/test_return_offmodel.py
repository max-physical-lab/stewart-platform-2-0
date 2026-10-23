"""Return off the tick in "model" without the wall clock (the live session's mode; the gate's other off-tick tests run
"proc"): catching/offtick.py's paths with Return's keys on a stub (promotion of the pending plan, stale across a new
flight, a told launch's plan counted when dropped), host/retlearn.py's contacts queued behind one outstanding fit and
drained by a new flight, and whole throws with a fixed round trip (a fake clock: deterministic). And the phase-1
defaults, pinned."""

from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

import catching.offtick
import host.retlearn
from catching.offtick import OffTick
from catching.offwire import Wire
from host.retlearn import Learner
from host.returnbits import SPEC, ReturnOff
from host.retzone import BUDGET
from tests.test_offtick_paths import Conn


def test_the_phase_1_defaults():
    assert SPEC.zone == 300.0 and SPEC.level is True and BUDGET == 2 and SPEC.early_delay == 0.03


class R(OffTick, ReturnOff):
    pending: tuple | None

    def __init__(self):
        self.spec = SimpleNamespace(plan_delay=0.015, early_delay=0.03)
        self.stats = {"plan_s": deque(), "plans": 0, "failed": 0, "jumps": 0, "late": 0, "stale": 0, "busy": 0,
                      "rtt_s": deque(), "step_s": deque(), "step_t": deque()}
        self.paths, self.strike, self.pending = ("p0",), "s0", None
        self._off = {"mode": "model", "out": None, "gen": 0, "waited": 0.0, "conn": Conn(), "wire": Wire(True),
                     "reset": False}

    def out(self, changed: dict, at=0.0, rtt=0.004, due=0.015, kind="_plan"):
        msg = (Wire(False).dumps(changed), 0.002, {"plans": 1})
        self._off["out"] = {"due": at + due, "refs": dict(self.__dict__), "gen": self._off["gen"], "t0": 0.0,
                            "at": at, "msg": msg, "rtt": rtt, "kind": kind}


def test_a_replan_of_a_pending_plan_takes_over_its_paths_and_strike():
    s = R()
    s.pending = (0.004, ("p1",), "s1")
    s.out({"pending": (0.02, ("p2",), "s2")})
    s._take(0.005)  # the tick did not take the pending one over: done here, as the worker did
    assert (s.paths, s.strike, s.pending) == (("p1",), "s1", (0.02, ("p2",), "s2")) and s.stats["stale"] == 0
    s = R()
    s.pending = (0.004, ("p1",), "s1")
    s.out({"pending": (0.02, ("p2",), "s2")})
    _, s.paths, s.strike = (0.004, ("p1",), "s1")  # the tick took it over first (host/returner.py pose)
    s.pending = None
    s._take(0.005)
    assert (s.paths, s.strike, s.pending) == (("p1",), "s1", (0.02, ("p2",), "s2")) and s.stats["stale"] == 0


def test_a_plan_called_for_the_last_flight_is_stale_after_a_new_one():
    s = R()
    s.out({"pending": (0.02, ("p2",), "s2")})
    Learner._new_flight(s)  # type: ignore[arg-type]  # (host/returner.py pose, host/retlearn.py _learn on a reset)
    s._take(0.005)
    assert s.pending is None and s.stats["stale"] == 1


def test_a_told_launch_dropped_busy_or_late_is_counted():
    s = R()
    s.out({"pending": (0.03, ("p2",), "s2")}, rtt=0.04, due=0.03, kind="_early")
    s._take(0.04)
    assert s.pending is None and s.stats["late"] == 1 and s.stats["lost"] == {"_early": 1}
    s.out({"zb": 1})
    assert s._told(0.05, np.zeros(3), np.zeros(3)) is None and s.stats["lost"] == {"_early": 2}  # busy


class Kappa:
    def __init__(self, log):
        self.log, self.sd = log, 0.02

    def observe(self, t, z, C, t_b, plate):
        self.log.append(("fit", t_b))
        return {"t": t_b}

    def law(self):
        return "after"

    def new_throw(self):
        self.log.append(("new_throw",))


class L(Learner):  # pyright: ignore[reportIncompatibleVariableOverride] — stand-ins for Return's parts
    def __init__(self, log):
        self.frames = deque([(0.0, np.zeros(3), np.eye(3))])
        self.contacts = [(0.0, 1, None, None), (0.01, 1, None, None)]
        self.kappa, self.level, self.paths, self.strike, self.past = Kappa(log), None, None, None, deque()  # pyright: ignore[reportAttributeAccessIssue]
        self.planner = SimpleNamespace(law="before", sig=None)  # pyright: ignore[reportAttributeAccessIssue]
        self.flight = SimpleNamespace(bounces=0, resets=1)  # pyright: ignore[reportAttributeAccessIssue]
        self.spec = SimpleNamespace(level=False)  # pyright: ignore[reportAttributeAccessIssue]
        self.z_b, self.ball, self.b_flight, self.b_seen = 0.0, None, 1, 0  # pyright: ignore[reportAttributeAccessIssue]
        self.stats, self.learn_out, self.now = {"learn_s": deque()}, None, 0.2
        self._off = {"mode": "model", "gen": 0, "waited": 0.0}


class Clock:
    """time.perf_counter, advancing `step` s a reading: every round trip (two readings) takes `step`."""

    def __init__(self, step: float):
        self.t, self.step = 0.0, step

    def perf_counter(self) -> float:
        self.t += self.step
        return self.t


def test_contacts_wait_behind_the_fit_out_and_a_new_flight_drains_them(monkeypatch):
    monkeypatch.setattr(host.retlearn, "call", lambda fn, args: (fn(*args), 0.001))
    monkeypatch.setattr(host.retlearn, "time", Clock(0.002))
    log: list = []
    s = L(log)
    s._contacts(0.2)
    assert log == [("fit", 0.0)] and len(s.contacts) == 1 and s.planner.law == "before"  # sent, not back yet
    assert s.learn_out is not None and s.learn_out[0] == 0.2  # (at the host's time, as plans)
    s._learnt(0.201)
    assert s.planner.law == "before"
    s._learnt(0.2025)  # back: applied, the next sent
    assert s.planner.law == "after" and log == [("fit", 0.0), ("fit", 0.01)] and s.learn_out is not None
    s._learn(SimpleNamespace(t=0.3, d_px=None), np.eye(3), True)  # a new flight: the fit out taken, then new_throw
    assert log[-1] == ("new_throw",) and s.learn_out is None and not s.contacts and s._off["gen"] == 1


@pytest.fixture
def clock(monkeypatch):
    def set_(step: float):
        monkeypatch.setattr(catching.offtick, "time", Clock(step))
        monkeypatch.setattr(host.retlearn, "time", Clock(step))
    return set_


def _throw(inc=0, **kw):
    from host.returner import target_of
    from returning.bench import case_of
    from returning.reach import INCOMING
    from returning.trial import run, setup
    _, _, ret = setup()
    _, D, H, T = INCOMING[inc]
    return run(case_of(D, H, T), target_of(ret.cam, ret.z_b, 1000.0, 180.0), "golf", seed=3, level=(0.6, -0.4),
               planner="model", **kw)


def test_model_with_a_fixed_round_trip_is_deterministic_and_drops_what_comes_late(clock):
    clock(0.002)
    a, la = _throw(throws=2)
    clock(0.002)
    b, lb = _throw(throws=2)
    assert np.array_equal(la["pos"], lb["pos"]) and a["plans"] > 0 and a["late"] == 0 and a["stale"] == 0
    assert a["kappa"]["n"] > 0 and a["level"]["n"] > 0  # (the fits came back and were applied)
    clock(0.05)  # longer than plan_delay and early_delay: every plan late
    c, _ = _throw(inc=3, told=True)
    assert c["plans"] == 0 and c["late"] > 0 and c["plans_lost"].get("_early") == 1 and not c["planned"]
