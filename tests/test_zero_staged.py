"""The staged re-zero (#230): an operator's trim that lands during the staged phase (before the stage, during it, between the machine's
ORIGIN and the publish) is never lost or overwritten; a Stop admitted during the staged phase discards the work: nothing is written
after it, the store's file is as it was, and Enable is not held."""

from __future__ import annotations

import math
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import caltrim, calwrites, rezero
from host.cal.calstore import CalStore
from host.served.stopadmission import StopAdmission, TrimFreeze
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import cal_file, write_cal_file  # noqa: F401  (cal_file: the shared fixture)
from tests.test_zero_lock_hold import _live, emu  # noqa: F401  (the emulator fixture)

TRIM_DEG = 0.5  # a trim on leg 0, the leg the re-zero makes read its truth
PHASES = ("before", "stage", "publish")


def _cal_path() -> Path:
    return Path(os.environ["SP2_CALIBRATION"])


def _hook(monkeypatch, name: str, action) -> None:
    """Run `action()` on the first call of rezero's `name` (after the original), on the caller's thread, with no lock held: the phase."""
    orig = getattr(rezero, name)
    fired = []

    def wrapped(*a, **k):
        out = orig(*a, **k)
        if not fired:
            fired.append(True)
            action()
        return out

    monkeypatch.setattr(rezero, name, wrapped)


def _phase(monkeypatch, phase: str, action) -> None:
    if phase == "stage":
        _hook(monkeypatch, "_still", action)  # the first still of the staged phase
    elif phase == "publish":
        _hook(monkeypatch, "_read_after", action)  # after the machine's ORIGIN, before the commit and the publish


@pytest.mark.parametrize("phase", PHASES)
def test_operator_trim_landing_in_the_staged_phase_is_kept(emu, monkeypatch, phase):
    s = emu
    live = _live(s)
    monkeypatch.setattr(caltrim, "post_job", lambda job: None)  # the trim stays unsaved (its save is the background thread's): an input the stage cannot see
    trims = []

    def trim() -> None:
        trims.append(caltrim.trim(live, 0, TRIM_DEG))

    if phase == "before":
        trim()  # landed before the stage
    else:
        _phase(monkeypatch, phase, trim)
    rev = s.calib.rev
    out = calwrites.zero_from_truth(s, [0], None, rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch)
    assert trims, f"the trim did not land in phase {phase}"
    expected = out["zero"][0] - math.radians(TRIM_DEG)  # the zero the re-zero made, with the operator's increment on top (a trim is -deg on the zero)
    assert s.host.cal[0] == pytest.approx(expected, abs=1e-9), f"phase {phase}: the trim was lost or overwritten"


def test_stop_in_the_staged_phase_discards_before_any_write(emu, monkeypatch):
    s = emu
    live = _live(s)
    before = _cal_path().read_bytes()
    msg = {"type": "power", "action": "stop"}

    def stop() -> None:
        live.stops.admit(id(msg), "stop", True, msg, frozenset())

    _hook(monkeypatch, "_still", stop)  # the Stop comes during the first still: nothing has been journaled or moved
    with pytest.raises(ValueError):
        calwrites.zero_from_truth(s, [0], None, s.calib.rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch)
    assert _cal_path().read_bytes() == before, "a discarded re-zero wrote the store"
    assert getattr(s.machine, "hold_enable", None) is None


def test_stop_between_origin_and_publish_rolls_the_machine_and_the_file_back(emu, monkeypatch):
    s = emu
    live = _live(s)
    turns, zero = tuple(s.calib.turns), tuple(s.calib.zero)
    msg = {"type": "power", "action": "stop"}

    def stop() -> None:
        live.stops.admit(id(msg), "stop", True, msg, frozenset())

    _hook(monkeypatch, "_read_after", stop)  # after ORIGIN (journaled, relabelled), before the publish
    with pytest.raises(ValueError):
        calwrites.zero_from_truth(s, [0], None, s.calib.rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch)
    doc = CalStore(_cal_path()).read()
    assert tuple(doc["turns"]) == turns and tuple(doc["zero"]) == pytest.approx(zero), "the file kept the discarded re-zero"
    assert "pending" not in doc, "the journal was left open"
    assert tuple(s.calib.turns) == turns and getattr(s.machine, "hold_enable", None) is None
