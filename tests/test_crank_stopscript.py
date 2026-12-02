"""stopScript on the crank-level rig holds whatever drives the legs (a run, a move's ramp, a stream), at the command the legs have
reached, and refuses only when nothing drives (host/cranklevel/rigengine.py script_stop; host/session/scriptverb.py stop_script)."""

from __future__ import annotations

import threading
from typing import Any
from types import SimpleNamespace

import numpy as np
import pytest

from host.cranklevel.rigengine import Engine
from host.session import scriptverb


def _engine(c_deg):
    e: Any = object.__new__(Engine)  # (a stub: the attributes a stop and a tick's command read)
    e.run, e.ramp_deg, e.stream_rad, e.task = None, None, None, "idle"
    e.c_deg = np.asarray(c_deg, float).copy()
    e.zero_deg = np.zeros(6)
    return e


def _live(eng):
    eng.lock = threading.RLock()
    return SimpleNamespace(crank=eng, admitted_epoch=lambda: 0)


def test_a_move_is_held_where_its_command_is(monkeypatch):
    e = _engine([10.0] * 6)
    e.ramp_deg = {"c0_deg": np.zeros(6), "dq_deg": np.ones(6), "T": 1.0, "t0": None, "legs": [0], "th_deg": [1.0] * 6, "trim": False}
    assert e.script_stop("the script was stopped") is True
    assert e.ramp_deg is None and np.array_equal(e.c_deg, [10.0] * 6), "dropped; the command reached stays"
    assert e._command(0.0, np.zeros(6), None) is None and np.array_equal(e.c_deg, [10.0] * 6), "the next tick sends the same command"


def test_a_stream_is_held_where_its_command_is():
    e = _engine([5.0] * 6)
    e.stream_rad = object()
    assert e.script_stop("the script was stopped") is True
    assert e.stream_rad is None and np.array_equal(e.c_deg, [5.0] * 6)


def test_nothing_driving_is_refused_as_a_stop_with_nothing_to_stop(monkeypatch):
    e = _engine([0.0] * 6)
    assert e.script_stop("x") is False
    with pytest.raises(ValueError, match="no script is running"):
        scriptverb.stop_script(_live(e), 2, {"type": "stopScript"})


def test_a_stopscript_on_a_move_is_answered_not_refused(monkeypatch):
    e = _engine([3.0] * 6)
    e.ramp_deg = {"c0_deg": np.zeros(6), "dq_deg": np.ones(6), "T": 1.0, "t0": None, "legs": [0], "th_deg": [1.0] * 6, "trim": False}
    scriptverb.stop_script(_live(e), 2, {"type": "stopScript"})  # must not raise
    assert e.ramp_deg is None


def test_a_trim_admitted_before_a_stop_writes_nothing_and_moves_nothing(monkeypatch):
    """calrun.trim on the crank rig is a ramp: a Stop admitted after the command voids it under the lock, before the zero is saved."""
    from host.calrun import calwrites

    def no_save(*a, **k):
        raise AssertionError("the zero was saved after a Stop")

    monkeypatch.setattr(calwrites, "_save_zero", no_save)
    e = _engine([10.0] * 6)
    e.m = SimpleNamespace(status=lambda: SimpleNamespace(state="on"))
    e.s = SimpleNamespace(calib=SimpleNamespace(rev=1))
    e.log = lambda *a: None
    e.lock = threading.RLock()
    epoch = 0
    live = SimpleNamespace(crank=e, stop_epoch=1)

    def check():
        if live.stop_epoch != epoch:
            raise ValueError("not run: a Stop came while it was certified")

    with pytest.raises(ValueError, match="a Stop came"):
        calwrites.trim(e, 0, 2.0, check=check)
    assert e.ramp_deg is None
