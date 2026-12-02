"""Item 7: calrun.zero.apply on the crank rig. (a) A trim ramp still under way when a zero is applied is dropped: the zero written is the
truth, and the ramp's remainder never resumes on it (probe: a trim ramp mid-way, zero.apply, then ticks send no ramp motion). (b) A
zero.apply admitted before a Stop is voided under the engine's lock, before anything is written (the epoch treatment)."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.calrun import calwrites
from host.cranklevel.rigengine import Engine


def _engine() -> Any:
    e: Any = object.__new__(Engine)
    e.lock = threading.RLock()
    e.s = SimpleNamespace(calib=SimpleNamespace(zero_error=np.zeros(6)), geom=None)
    e.m = SimpleNamespace(calib=None)
    e.log = lambda *a, **k: None
    e.c_deg = np.full(6, 10.0)
    e.zero_deg = np.zeros(6)
    e.ramp_deg = None
    e.run = None
    e.stream_rad = None
    return e


def test_a_zero_applied_during_a_trim_ramp_drops_the_ramp(monkeypatch):
    monkeypatch.setattr(calwrites, "zero_from_truth", lambda *a, **k: {"turns": [0] * 6})
    e = _engine()
    e.c_deg = np.array([10.75, 10, 10, 10, 10, 10.0])  # the trim's ramp mid-way on leg 0
    e.ramp_deg = {"c0_deg": np.full(6, 10.0), "dq_deg": np.array([1.5, 0, 0, 0, 0, 0.0]), "T": 1.0, "t0": 0.0, "legs": [0], "th_deg": None, "trim": True, "theta_deg": np.full(6, 10.0)}
    calwrites.zero_apply(e, [0], None, None)
    assert e.ramp_deg is None, "the trim's remainder survived a zero.apply"
    assert e.tick_command(1.0, np.zeros(6), None) is None, "a tick after the zero sends ramp motion"


def test_a_zero_apply_admitted_before_a_stop_writes_nothing(monkeypatch):
    wrote: list = []
    monkeypatch.setattr(calwrites, "zero_from_truth", lambda *a, **k: wrote.append(a) or {"turns": [0] * 6})
    e = _engine()
    stop_epoch = [0]

    def check(epoch):  # (the Stop check the crank path makes under eng.lock: live.stops.check)
        if epoch != stop_epoch[0]:
            raise ValueError("a Stop came")

    live = SimpleNamespace(crank=e, admitted_epoch=lambda: 0, stops=SimpleNamespace(check=check))
    stop_epoch[0] = 1  # a Stop came after the zero.apply was admitted (epoch 0)
    with pytest.raises(ValueError, match="Stop came"):
        calwrites.crank_write(live, "zero.apply", {"type": "calrun", "legs": [0], "source": "manual", "truth_deg": None}, None, None, None)
    assert wrote == [], "a zero was written by a zero.apply a Stop voided"
