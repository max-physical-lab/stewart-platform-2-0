"""calrun.zero.apply{source: skip} (host/skipapply.py): the refusals that come before any store or re-zero are pure: no pending skip, a stale one,
legs that are not the pending skip's, legs that moved since the second still. The write itself (the store, the re-zero) is the emu gate's (X2)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from host import calib as _calib
from host import skipapply
from host.calsign import Verdict
from host.crankrig.crankmap import Refused
from host.skipmonitor import Pending

Q2 = [0.0, 0.0, 0.02, 0.0, 0.0, 0.0]


def _eng(q=Q2):
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state="off", q=np.asarray(q, float)))
    return SimpleNamespace(m=machine, s=SimpleNamespace(calib=SimpleNamespace(zero_error=np.zeros(6))))


def _live(pending=None):
    mon = SimpleNamespace(pending=pending, record=lambda row: None)
    return SimpleNamespace(skip=mon)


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


def test_no_write_without_the_wiring_sign_off(monkeypatch):
    """A fresh, agreeing, still pending skip is not written on its own: without a valid sign-off (calrun.signoff) zero_apply is never called."""
    from host import calverbs

    calls = []
    monkeypatch.setattr(calverbs, "zero_apply", lambda *a, **k: calls.append(a) or "wrote")
    monkeypatch.setattr(skipapply, "signed", lambda: Verdict(False, "unsigned", False, "[unsigned] not signed off"))
    with pytest.raises(Refused, match="sign-off"):
        skipapply.apply(_live(_pending()), _eng(), {"legs": "2", "expect_rev": 1})
    assert calls == []


def test_an_unreadable_calibration_file_is_not_signed(tmp_path, monkeypatch):
    monkeypatch.setattr(_calib, "default_path", lambda: tmp_path / "absent.json")
    v = skipapply.signed()
    assert v.ok is False  # an absent file is never a sign-off
