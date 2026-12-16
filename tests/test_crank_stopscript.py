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
from tests.livestub import live_stub


def _engine(c_deg):
    e: Any = object.__new__(Engine)  # (a stub: the attributes a stop and a tick's command read)
    e.run, e.ramp_deg, e.stream_rad, e.task = None, None, None, "idle"
    e.c_deg = np.asarray(c_deg, float).copy()
    e.zero_deg = np.zeros(6)
    return e


def _live(eng):
    eng.lock = threading.RLock()
    return live_stub(crank=eng, admitted_epoch=lambda: 0)


def test_a_move_is_held_where_its_command_is(monkeypatch):
    e = _engine([10.0] * 6)
    e.ramp_deg = {
        "c0_deg": np.zeros(6),
        "dq_deg": np.ones(6),
        "T": 1.0,
        "t0": None,
        "legs": [0],
        "th_deg": [1.0] * 6,
        "trim": False,
    }
    assert e.script_stop("the script was stopped") is True
    assert e.ramp_deg is None and np.array_equal(e.c_deg, [10.0] * 6), "dropped; the command reached stays"
    assert e.tick_command(0.0, np.zeros(6), None) is None and np.array_equal(e.c_deg, [10.0] * 6), (
        "the next tick sends the same command"
    )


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
    e.ramp_deg = {
        "c0_deg": np.zeros(6),
        "dq_deg": np.ones(6),
        "T": 1.0,
        "t0": None,
        "legs": [0],
        "th_deg": [1.0] * 6,
        "trim": False,
    }
    scriptverb.stop_script(_live(e), 2, {"type": "stopScript"})  # must not raise
    assert e.ramp_deg is None


def test_a_trim_admitted_before_a_stop_writes_nothing_and_moves_nothing(monkeypatch):
    """calrun.trim on the crank rig is a ramp: a Stop admitted after the command voids it under the lock, before the zero is saved."""
    from host.calrun import calwrites

    def no_save(*a, **k):
        raise AssertionError("the zero was saved after a Stop")

    monkeypatch.setattr(calwrites, "save_zero", no_save)
    e = _engine([10.0] * 6)
    e.m = SimpleNamespace(status=lambda: SimpleNamespace(state="on"))
    e.s = SimpleNamespace(
        calib=SimpleNamespace(rev=1, zero=(0.0,) * 6)
    )  # (the staging reads the file's zero: calwrites._stage_trim, #268)
    e.log = lambda *a: None
    e.lock = threading.RLock()
    from tests.livestub import stops_for

    stops = stops_for(SimpleNamespace(vision=None, session=None))
    epoch = stops.epoch
    stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # a Stop came since the command

    with pytest.raises(calwrites.Refused, match="a Stop came"):
        calwrites.trim(e, 0, 2.0, stops=stops, epoch=epoch)
    assert e.ramp_deg is None


def test_a_stop_mid_trim_restores_the_applied_zero_and_holds_the_command(monkeypatch):
    """Item 4: a 1.5° trim ramp at its midpoint, then a Stop. The command holds where it is (no further motion over ticks), the zero is
    the one the machine applied (zero0 − the half that moved: −0.75 on leg 0, not the full −1.5 the trim wrote at once), the reading it
    holds is unchanged, and the next trim starts from the applied zero."""
    from host.calrun import calwrites, trimsettle

    saved: list = []
    monkeypatch.setattr(
        calwrites, "save_zero", lambda base, zero, *a, **k: saved.append(np.degrees(np.asarray(zero))) or base
    )
    e = _engine([10.0] * 6)
    e.s = SimpleNamespace(calib=SimpleNamespace(zero_error=np.zeros(6)), geom=None)
    e.m = SimpleNamespace(calib=None)
    e.log = lambda *a, **k: None
    e.settle = trimsettle.settle_trim  # (the hub's injection, realbuild)
    dq = 1.5
    e.zero_deg = np.array([-dq, 0, 0, 0, 0, 0], float)  # the trim wrote its full zero at once
    e.c_deg = np.array([10.0 + dq / 2, 10.0, 10.0, 10.0, 10.0, 10.0])  # the command is at the midpoint
    e.ramp_deg = {
        "c0_deg": np.full(6, 10.0),
        "dq_deg": np.array([dq, 0, 0, 0, 0, 0.0]),
        "T": 1.0,
        "t0": None,
        "legs": [0],
        "th_deg": None,
        "trim": True,
        "theta_deg": np.full(6, 10.0),
    }  # theta_deg: zero0 (0) + command at the ramp's start (10)
    live = _live(e)
    scriptverb.stop_script(live, 2, {"type": "stopScript"})
    assert e.ramp_deg is None
    applied = e.zero_deg.copy()
    assert abs(applied[0] - (-0.75)) < 1e-9, f"the zero is the applied one, not the full trim: {applied[0]}"
    assert saved and abs(saved[-1][0] - (-0.75)) < 1e-9, "the applied zero is what the store keeps"
    # the reading after the Stop is the one the ramp held (theta at its start, 10 deg): the write at once had moved it to 9.25 (the
    # half not yet applied); the settle takes that half back out of the zero, so the reading is the applied one
    assert np.allclose(e.c_deg + e.zero_deg, np.full(6, 10.0)), "the reading after the Stop is not the applied one"
    held = e.c_deg.copy()
    for _ in range(50):  # the ticks after the Stop send the same command: no further motion
        assert e.tick_command(0.0, np.zeros(6), None) is None
    assert np.array_equal(e.c_deg, held)
    # the next trim starts from the applied zero (calwrites.trim reads eng.zero_deg as its base)
    assert np.allclose(e.zero_deg, applied)


def test_stopscript_is_a_row_on_the_crank_rig_so_the_host_admits_the_stop_a_crank_run_needs():
    """The script row runs on both rigs (verbtable `script`: rigs=BOTH), so a crank page can start a run; its Stop must be admitted
    there too, or the run cannot be stopped (admit_common: not_on_rig). The crank handler is scriptverb.stop_script (pinned above)."""
    from host.contract import verbs

    row = verbs.find({"type": "stopScript"})
    assert row is not None and verbs.CRANK in row.rigs and verbs.PLATFORM in row.rigs
    assert verbs.allowed(row, "real", verbs.CRANK) is None
    assert verbs.allowed(row, "emu", verbs.CRANK) is None
