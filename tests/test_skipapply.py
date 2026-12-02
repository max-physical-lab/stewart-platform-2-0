"""calrun.zero.apply{source: skip} (host/calrun/skipapply.py): the refusals that come before any store or re-zero are pure: no pending skip, a stale one,
legs that are not the pending skip's, legs that moved since the second still. The write itself (the store, the re-zero) is the emu gate's."""

from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import skipapply
from host.base.refused import Refused
from host.calrun.skipmonitor import Pending
from tests.livestub import stops_for

Q2 = [0.0, 0.0, 0.02, 0.0, 0.0, 0.0]


def _eng(q=Q2):
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state="off", q=np.asarray(q, float)))
    return SimpleNamespace(m=machine, s=SimpleNamespace(calib=SimpleNamespace(zero_error=np.zeros(6))))


def _live(pending=None):
    mon = SimpleNamespace(pending=pending, record=lambda row: None)
    live = SimpleNamespace(skip=mon)
    live.stops = stops_for(live)  # the gate's Stop check (a real admission, as RealLive builds it)
    return live


def _pending(at=None, legs=(2,)):
    return Pending(legs=legs, corrections={2: 1.125}, q2=Q2, at=time.monotonic() if at is None else at, reason="two trusted stills agree")


def test_no_pending_skip_is_refused():
    with pytest.raises(Refused, match="no skip pending"):
        skipapply.apply(_live(None), _eng(), {"legs": "2", "expect_rev": 1})


def test_a_stale_pending_skip_is_refused():
    with pytest.raises(Refused, match="old"):
        skipapply.apply(_live(_pending(at=time.monotonic() - 11.0)), _eng(), {"legs": "2", "expect_rev": 1})


def test_the_legs_must_be_the_pending_skips():
    with pytest.raises(Refused, match="not the pending"):
        skipapply.apply(_live(_pending()), _eng(), {"legs": "1", "expect_rev": 1})


def test_a_leg_that_moved_since_the_second_still_is_refused():
    moved = [0.0, 0.0, 0.02 + 0.2, 0.0, 0.0, 0.0]  # 0.2 rad: far past STILL
    with pytest.raises(Refused, match="moved"):
        skipapply.apply(_live(_pending()), _eng(moved), {"legs": "2", "expect_rev": 1})


def test_the_ttl_is_ten_seconds():
    assert skipapply.SKIP_TTL == 10.0


def test_the_gate_takes_the_legs_the_session_drives_not_the_stores_newest_fit(tmp_path, monkeypatch):
    """The skip was judged on the session's legs (host/camera/visionwork.py applied_geom): with none, the store's board model must be
    usable; with an identification applied, the store's board model does not matter."""
    import json

    store = tmp_path / "calibration.json"
    store.write_text(json.dumps({"rev": 1, "geomfit": {"accepted": True}}))  # a newer accepted fit, no board model
    monkeypatch.setattr(skipapply._calib, "default_path", lambda: store)
    monkeypatch.setattr(skipapply.calwrites, "zero_apply", lambda *a, **k: "applied")
    eng = _eng()
    eng.s.applied = SimpleNamespace(geom=None)
    with pytest.raises(Refused, match="no usable vision model"):
        skipapply.apply(_live(_pending()), eng, {"legs": "2", "expect_rev": 1})
    eng.s.applied = SimpleNamespace(geom={"mech": {}})
    assert skipapply.apply(_live(_pending()), eng, {"legs": "2", "expect_rev": 1}) == "applied"
