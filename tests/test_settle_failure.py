"""Round 7 P5: a Stop whose trim zero cannot be saved still stops the machine. The settle never raises (a failed save is recorded and
refused after the Stop), and the ramp drop and the power stop are never skipped. The verbs are the real ones on a real Engine
(object.__new__: the attributes the stop methods read); only the store write (`calwrites._save_zero`) is made to fail."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.calrun import calwrites
from host.cranklevel import rigverbs
from host.cranklevel.rigengine import Engine
from host.session import powerverb, scriptverb


def _engine(calls: list) -> Engine:
    eng: Any = object.__new__(Engine)
    eng.lock = threading.RLock()
    eng.log = lambda *a, **k: None
    eng.settle = calwrites.settle_trim
    eng.settle_error = None
    eng.s = SimpleNamespace(calib=SimpleNamespace(rev=1), geom=None)
    eng.m = SimpleNamespace(calib=None, power=lambda action, *a: calls.append(action))
    eng.zero_deg = np.zeros(6)
    eng.c_deg = np.full(6, 0.5)
    eng.ramp_deg = {"trim": True, "theta_deg": np.full(6, 2.0), "c0_deg": np.zeros(6), "dq_deg": np.zeros(6), "T": 1.0, "t0": None,
                    "legs": [], "th_deg": None}
    eng.stream_rad, eng.task, eng.enabling, eng.rebased, eng.held_deg = None, None, None, 0, None
    eng.run_live = lambda: False
    eng.run_end = lambda *a, **k: None
    return cast(Engine, eng)


def _boom(*a, **k):
    raise OSError("calibration file unreadable (probe)")


def test_a_settle_whose_save_raises_settles_the_zero_in_memory_and_says_so(monkeypatch):
    calls: list = []
    eng = _engine(calls)
    monkeypatch.setattr(calwrites, "_save_zero", _boom)
    assert eng.settle_trim() is True, "the settle raised or lost the ramp"  # never raises (any error, not only a store conflict)
    assert np.allclose(eng.zero_deg, 2.0 - 0.5), "the zero did not settle in memory to the applied one"
    assert eng.settle_error is not None and "OSError" in eng.settle_error


def test_a_script_stop_whose_save_fails_still_drops_the_ramp_and_is_refused_after(monkeypatch):
    calls: list = []
    eng = _engine(calls)
    monkeypatch.setattr(calwrites, "_save_zero", _boom)
    live = SimpleNamespace(crank=eng)
    with pytest.raises(ValueError, match="not saved"):
        scriptverb.stop_script(cast(Any, live), None, {"type": "stopScript"})
    assert eng.ramp_deg is None, "the trim ramp was not dropped: the crank keeps ramping"


def test_a_power_stop_whose_save_fails_still_brakes_and_is_refused_after(monkeypatch):
    calls: list = []
    eng = _engine(calls)
    monkeypatch.setattr(calwrites, "_save_zero", _boom)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None: e.do_stop("operator (page)"))
    live = SimpleNamespace(crank=eng, _guarded=lambda fn, name: fn)
    with pytest.raises(ValueError, match="not saved"):
        powerverb.power(cast(Any, live), {"type": "power", "action": "stop"})
    assert "stop" in calls, "the power stop was not sent after the failed save"
    assert eng.ramp_deg is None


def test_a_settle_error_from_an_earlier_stop_is_not_reported_by_a_later_one(monkeypatch):
    calls: list = []
    eng = _engine(calls)
    eng.settle_error = "OSError: an earlier stop's"
    eng.ramp_deg = None  # no trim under way: nothing to settle
    scriptverb.stop_script(cast(Any, SimpleNamespace(crank=eng)), None, {"type": "stopScript"}) if eng.run_live() else None
    assert eng.settle_trim() is False
    assert eng.settle_error is None


def test_a_settle_that_raises_still_lets_the_stop_drop_the_ramp_and_brake(monkeypatch):
    """The finally: whatever the settle raises (a bug, not only a failed save), the ramp is dropped and the power stop is sent."""
    calls: list = []
    eng = _engine(calls)

    def bug(_eng):
        raise RuntimeError("settle bug (probe)")

    eng.settle = bug
    live = SimpleNamespace(crank=eng)
    with pytest.raises(RuntimeError):
        scriptverb.stop_script(cast(Any, live), None, {"type": "stopScript"})
    assert eng.ramp_deg is None, "the ramp was not dropped after the settle raised"

    eng2 = _engine(calls)
    eng2.settle = bug
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None: e.do_stop("operator (page)"))
    with pytest.raises(RuntimeError):
        powerverb.power(cast(Any, SimpleNamespace(crank=eng2, _guarded=lambda fn, name: fn)), {"type": "power", "action": "stop"})
    assert "stop" in calls, "the power stop was skipped after the settle raised"
