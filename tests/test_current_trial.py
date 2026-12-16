"""A trial drive current (host/calrun/calcurrent.py) is published and never written: it ends on `end` or on its page no longer leading, once
the G474 is off (#821). And the written current a Stop voided goes back (`_roll_back_current`)."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from host.base.refused import Refused
from host.camera import visioncal
from host.calrun import calcurrent, calhandlers
from host.link.calmodel import Calib
from tests.livestub import live_stub, session_stub
from tests.livestub import LeaseStub

FILE = (3000,) * 6


def _rig(state: str = "off"):
    calib = Calib(legmap=tuple(range(6)), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6, rev=7)
    st = SimpleNamespace(state=state)
    sent: list = []
    machine = SimpleNamespace(status=lambda: st, set_calib=sent.append)
    session = session_stub(calib=calib, machine=machine)
    live = live_stub(session=session, crank=None, current_trial=None, lease=LeaseStub(holder=1), stops=None)
    return live, st, sent


@pytest.fixture(autouse=True)
def no_file_write(monkeypatch):
    def write(*a, **k):
        raise AssertionError("a trial wrote the calibration file")

    monkeypatch.setattr(calcurrent.calibio, "store_write", write)


def test_a_trial_is_published_and_not_written():
    live, _, sent = _rig()
    calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    assert sent[-1].current_ma == (800,) * 6 == live.session.calib.current_ma
    assert live.current_trial.back == FILE


def test_a_second_trial_still_brings_back_the_first_current():
    live, _, _ = _rig()
    calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    calcurrent.apply(live, {"ma": 500, "trial": True}, page=1)
    assert live.current_trial.back == FILE


def test_a_trial_ends_when_its_page_no_longer_leads_and_only_once_off():
    live, st, sent = _rig()
    calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    released: list = []
    live.session.drive_power = released.append
    calcurrent.expire(live, True)
    assert live.current_trial is not None and not released, "its page still leads"
    live.lease.holder, st.state = None, "on"
    calcurrent.expire(live, False)
    assert not released, "a motion still running is let end"
    calcurrent.expire(live, True)
    assert released == ["release"] and sent[-1].current_ma == (800,) * 6, "nothing is published under power"
    st.state = "off"
    calcurrent.expire(live, True)
    assert live.current_trial is None and sent[-1].current_ma == FILE


def test_end_is_refused_under_power_and_publishes_the_file_current_once_off():
    live, st, sent = _rig()
    calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    st.state = "on"
    with pytest.raises(Refused, match="release first"):
        calcurrent.apply(live, {"end": True}, page=1)
    st.state = "off"
    calcurrent.apply(live, {"end": True}, page=1)
    assert sent[-1].current_ma == FILE and live.current_trial is None


def test_a_swapped_session_is_not_given_the_old_trials_current():
    live, _, sent = _rig()
    calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    live.session, n = SimpleNamespace(), len(sent)
    assert calcurrent.end_trial(live) and live.current_trial is None and len(sent) == n


def test_a_trial_out_of_range_or_under_power_is_refused():
    live, st, sent = _rig()
    with pytest.raises(Refused, match="six values"):
        calcurrent.apply(live, {"ma": 50, "trial": True}, page=1)
    st.state = "on"
    with pytest.raises(Refused, match="only while off"):
        calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    assert not sent and live.current_trial is None


def test_a_trial_a_stop_voided_publishes_nothing():
    live, _, sent = _rig()

    def commit(epoch, lock, write):
        raise ValueError("a Stop came")

    live.stops = SimpleNamespace(commit=commit)
    with pytest.raises(Refused, match="Stop came"):
        calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    assert not sent and live.current_trial is None


def _stores(monkeypatch) -> list:
    """The file writes made, as the `current_ma` each left."""
    wrote: list = []

    def store_write(base, actor, reason, mutate, keys, **kw):
        doc = {"rev": len(wrote) + 8}
        mutate(doc)
        wrote.append(doc["current_ma"])
        return doc

    monkeypatch.setattr(calcurrent.calibio, "store_write", store_write)
    monkeypatch.setattr(
        calcurrent.calibio, "adopt", lambda base, doc, zero: replace(base, current_ma=tuple(doc["current_ma"]))
    )
    return wrote


def test_a_written_current_drops_the_trial(monkeypatch):
    live, _, _ = _rig()
    calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    wrote = _stores(monkeypatch)
    calcurrent.apply(live, {"ma": 2000}, page=1)
    assert wrote == [[2000] * 6] and live.current_trial is None


def test_a_stop_during_the_files_write_rolls_it_back(monkeypatch):
    live, _, sent = _rig()
    wrote = _stores(monkeypatch)

    def commit(epoch, lock, write):
        raise ValueError("a Stop came")

    live.stops = SimpleNamespace(precheck=lambda epoch, trim=False: None, commit=commit)
    with pytest.raises(Refused, match="Stop came"):
        calcurrent.apply(live, {"ma": 2000}, page=1)
    assert wrote == [[2000] * 6, list(FILE)], "the file's current goes back"
    assert live.session.calib.current_ma == FILE and not sent


def test_cal_status_says_what_the_drives_are_booted_with(monkeypatch):
    live, _, _ = _rig()
    calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    said: list = []
    monkeypatch.setattr(calhandlers.calreads, "read", lambda msg, kind=None: {"rev": 1, "current_ma": list(FILE)})
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda live, page, msg, data: said.append(data))
    calhandlers.read(live, 1, {"type": "cal", "action": "status"})
    applied = calhandlers.calreads.applied_view(
        1, live.session.applied.rev
    )  # (status also says which rev the session applied)
    assert said == [
        {
            "rev": 1,
            "current_ma": list(FILE),
            "current_live_ma": [800] * 6,
            **applied,
            "board": visioncal.board_view(live),
        }
    ]


def test_a_refused_trial_changes_neither_session_nor_trial(monkeypatch):
    live, _, _ = _rig()
    base = live.session.calib

    def refuse(new):
        raise ValueError("cal_pending: daemon calibration not confirmed")

    monkeypatch.setattr(live.session.machine, "set_calib", refuse)
    with pytest.raises(Refused, match="cal_pending"):
        calcurrent.apply(live, {"ma": 800, "trial": True}, page=1)
    assert live.current_trial is None and live.session.calib is base
