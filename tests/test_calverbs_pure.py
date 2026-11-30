"""The calibration verbs (12 §3.5; host/cal/calwrites.py), pure: a calibration file in a temporary directory (SP2_CALIBRATION), no hub, no link.

cal.* reads are free; calrun.restore is off-only and at the rev the page saw. The status
document's keys are pinned here (its golden shape)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host.cal import calib, calreads, calwrites
from host import verbs
from host.served import realcmd
from host.cal.calstore import CalStore

GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"by": "test"}}


@pytest.fixture
def cal_file(tmp_path, monkeypatch):
    path = tmp_path / "calibration.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    calib.save(calib.validate(GOOD), path)
    return path


def live_in(state: str, out: list):
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state=state))
    return SimpleNamespace(session=SimpleNamespace(machine=machine), _out=out.append, crank=None)


def test_status_has_the_golden_keys(cal_file):
    doc = calreads.status()
    assert set(doc) == {"path", "rev", "legmap", "sign_keys", "zero", "turns", "current_ma", "trim_pending", "pending", "history"}  # no sign-off (11-30)
    assert doc["rev"] == 1 and doc["turns"] == [0, 1, -2, 0, 0, 3]


def test_history_lists_the_revs_and_refuses_a_limit_out_of_range(cal_file):
    CalStore(cal_file).update("host:save", "a second rev", lambda d: d.update(current_ma=[1100] * 6))
    rows = calreads.history(50)
    assert [r["rev"] for r in rows] == [1, 2] and rows[-1]["reason"] == "a second rev"
    with pytest.raises(ValueError, match="limit"):
        calreads.history(0)


def test_diff_gives_the_old_and_new_of_each_changed_key(cal_file):
    CalStore(cal_file).update("host:save", "current", lambda d: d.update(current_ma=[1100] * 6))
    got = calreads.diff(1, 2)
    assert got["current_ma"] == [[1000] * 6, [1100] * 6]


def test_a_read_answers_the_page_with_its_id_and_ok(cal_file):
    out: list = []
    msg = {"type": "cal", "action": "status", "id": "abc"}
    handler = verbs.handler_for(realcmd.REAL_HANDLERS, msg)
    assert handler is not None
    handler(live_in("off", out), 7, msg)
    assert out[0]["type"] == "cal" and out[0]["ok"] is True and out[0]["id"] == "abc" and out[0]["to"] == 7
    assert out[0]["data"]["rev"] == 1


def test_restore_is_off_only_and_at_the_rev_the_page_saw(cal_file):
    CalStore(cal_file).update("host:save", "a second rev", lambda d: d.update(current_ma=[1100] * 6))
    out: list = []
    with pytest.raises(ValueError, match="not off"):
        calwrites.restore(live_in("on", out), {"rev": 1, "expect_rev": 2})
    with pytest.raises(ValueError, match="reload"):
        calwrites.restore(live_in("off", out), {"rev": 1, "expect_rev": 1})
    calwrites.restore(live_in("off", out), {"rev": 1, "expect_rev": 2})
    assert CalStore(cal_file).rev() == 3 and CalStore(cal_file).read()["current_ma"] == [1000] * 6


def test_the_reads_are_free_and_there_is_no_sign_off():
    rows = {v.name: v for v in verbs.rows()}
    assert "calrun.signoff" not in rows
    assert rows["cal.status"].lease == "free"
    assert rows["calrun.restore"].drives is True
