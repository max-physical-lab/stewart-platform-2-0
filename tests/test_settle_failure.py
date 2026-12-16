"""Round 7 P5: a Stop whose trim zero cannot be saved still stops the machine. The settle never raises (a failed save is recorded and
refused after the Stop), and the ramp drop and the power stop are never skipped. The verbs are the real ones on a real Engine
(object.__new__: the attributes the stop methods read); only the store write (`calwrites.save_zero`) is made to fail."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from tests.livestub import live_stub, power_live
from typing import Any, cast

import numpy as np
import pytest

from host.calrun import calwrites, trimsettle
from host.cranklevel import rigverbs
from host.cranklevel.rigengine import Engine
from host.session import powerverb, scriptverb


def make_engine(calls: list) -> Engine:
    eng: Any = object.__new__(Engine)
    eng.lock = threading.RLock()
    eng.log = lambda *a, **k: None
    eng.settle = trimsettle.settle_trim
    eng.settle_error = None
    eng.s = SimpleNamespace(calib=SimpleNamespace(rev=1), geom=None)
    eng.m = SimpleNamespace(calib=None, power=lambda action, *a: calls.append(action))
    eng.zero_deg = np.zeros(6)
    eng.c_deg = np.full(6, 0.5)
    eng.ramp_deg = {
        "trim": True,
        "theta_deg": np.full(6, 2.0),
        "c0_deg": np.zeros(6),
        "dq_deg": np.zeros(6),
        "T": 1.0,
        "t0": None,
        "legs": [],
        "th_deg": None,
    }
    eng.stream_rad, eng.task, eng.enabling, eng.rebased, eng.held_deg = None, None, None, 0, None
    eng.run = None  # no run under way (the Stop's run-end reads it: host/cranklevel/stopstate.py)
    eng.run_live = lambda: False
    eng.run_end_state = lambda *a, **k: lambda: None  # (no run to end: the Stop's run-end I/O is none)
    return cast(Engine, eng)


def _settle(eng):
    """The Stop's settle as the Stop runs it: staged under the lock, saved after it is released (#254)."""
    with eng.lock:
        pend = eng.settle_trim()
    if pend:
        pend.save()
    return pend


def _boom(*a, **k):
    raise OSError("calibration file unreadable (probe)")


def test_a_settle_whose_save_raises_settles_the_zero_in_memory_and_says_so(monkeypatch):
    calls: list = []
    eng = make_engine(calls)
    monkeypatch.setattr(calwrites, "save_zero", _boom)
    assert _settle(eng), "the settle raised or lost the ramp"  # never raises (any error, not only a store conflict)
    assert np.allclose(eng.zero_deg, 2.0 - 0.5), "the zero did not settle in memory to the applied one"
    assert eng.settle_error is not None and "OSError" in eng.settle_error


def test_a_script_stop_whose_save_fails_still_drops_the_ramp_and_is_refused_after(monkeypatch):
    calls: list = []
    eng = make_engine(calls)
    monkeypatch.setattr(calwrites, "save_zero", _boom)
    live = live_stub(crank=eng)
    with pytest.raises(ValueError, match="not saved"):
        scriptverb.stop_script(cast(Any, live), None, {"type": "stopScript"})
    assert eng.ramp_deg is None, "the trim ramp was not dropped: the crank keeps ramping"


def test_a_power_stop_whose_save_fails_still_brakes_and_is_refused_after(monkeypatch):
    calls: list = []
    eng = make_engine(calls)
    monkeypatch.setattr(calwrites, "save_zero", _boom)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None, epoch=None: e.do_stop("operator (page)"))
    live = power_live(eng)
    with pytest.raises(ValueError, match="not saved"):
        powerverb.power(cast(Any, live), {"type": "power", "action": "stop"})
    assert "stop" in calls, "the power stop was not sent after the failed save"
    assert eng.ramp_deg is None


def test_a_settle_error_from_an_earlier_stop_is_not_reported_by_a_later_one(monkeypatch):
    calls: list = []
    eng = make_engine(calls)
    eng.settle_error = "OSError: an earlier stop's"
    eng.ramp_deg = None  # no trim under way: nothing to settle
    scriptverb.stop_script(
        cast(Any, SimpleNamespace(crank=eng)), None, {"type": "stopScript"}
    ) if eng.run_live() else None
    assert _settle(eng) is None
    assert eng.settle_error is None


def test_a_settle_that_raises_still_lets_the_stop_drop_the_ramp_and_brake(monkeypatch):
    """The finally: whatever the settle raises (a bug, not only a failed save), the ramp is dropped and the power stop is sent."""
    calls: list = []
    eng = make_engine(calls)

    def bug(_eng):
        raise RuntimeError("settle bug (probe)")

    eng.settle = bug
    live = live_stub(crank=eng)
    with pytest.raises(RuntimeError):
        scriptverb.stop_script(cast(Any, live), None, {"type": "stopScript"})
    assert eng.ramp_deg is None, "the ramp was not dropped after the settle raised"

    eng2 = make_engine(calls)
    eng2.settle = bug
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None, epoch=None: e.do_stop("operator (page)"))
    with pytest.raises(RuntimeError):
        powerverb.power(cast(Any, power_live(eng2)), {"type": "power", "action": "stop"})
    assert "stop" in calls, "the power stop was skipped after the settle raised"
