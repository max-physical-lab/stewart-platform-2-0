"""The calibration verbs (12 §3.5; host/calverbs.py), pure: a calibration file in a temporary directory (SP2_CALIBRATION), no hub, no link.

cal.* reads are free; calrun.signoff is the playground's only (gui_only); calrun.restore is off-only and at the rev the page saw. The status
document's keys are pinned here (its golden shape)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host import calib, calverbs, verbs
from host.calstore import CalStore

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
    doc = calverbs.status()
    assert set(doc) == {"path", "rev", "sign", "legmap", "sign_keys", "zero", "turns", "current_ma", "trim_pending", "pending", "history"}
    assert set(doc["sign"]) == {"ok", "code", "msg", "warnings"}
    assert doc["rev"] == 1 and doc["turns"] == [0, 1, -2, 0, 0, 3]


def test_history_lists_the_revs_and_refuses_a_limit_out_of_range(cal_file):
    CalStore(cal_file).update("host:save", "a second rev", lambda d: d.update(current_ma=[1100] * 6))
    rows = calverbs.history(50)
    assert [r["rev"] for r in rows] == [1, 2] and rows[-1]["reason"] == "a second rev"
    with pytest.raises(ValueError, match="limit"):
        calverbs.history(0)


def test_diff_gives_the_old_and_new_of_each_changed_key(cal_file):
    CalStore(cal_file).update("host:save", "current", lambda d: d.update(current_ma=[1100] * 6))
    got = calverbs.diff(1, 2)
    assert got["current_ma"] == [[1000] * 6, [1100] * 6]


def test_a_read_answers_the_page_with_its_id_and_ok(cal_file):
    out: list = []
    calverbs.run(live_in("off", out), 7, {"type": "cal", "action": "status", "id": "abc"})
    assert out[0]["type"] == "cal" and out[0]["ok"] is True and out[0]["id"] == "abc" and out[0]["to"] == 7
    assert out[0]["data"]["rev"] == 1


def test_signoff_needs_its_statement_and_the_rev_the_operator_saw(cal_file):
    out: list = []
    with pytest.raises(ValueError, match="statement"):
        calverbs.run(live_in("off", out), 7, {"type": "calrun", "action": "signoff", "statement": "ok", "basis": "operator", "expect_rev": 1})
    with pytest.raises(ValueError, match="changed|rev"):
        calverbs.run(live_in("off", out), 7, {"type": "calrun", "action": "signoff", "statement": "wiring checked", "basis": "operator", "expect_rev": 9})
    calverbs.run(live_in("off", out), 7, {"type": "calrun", "action": "signoff", "statement": "wiring checked", "basis": "operator", "expect_rev": 1})
    assert CalStore(cal_file).read()["signoff"]["by"] == "page#7"


def test_restore_is_off_only_and_at_the_rev_the_page_saw(cal_file):
    CalStore(cal_file).update("host:save", "a second rev", lambda d: d.update(current_ma=[1100] * 6))
    out: list = []
    with pytest.raises(ValueError, match="not off"):
        calverbs.restore(live_in("on", out), {"rev": 1, "expect_rev": 2})
    with pytest.raises(ValueError, match="reload"):
        calverbs.restore(live_in("off", out), {"rev": 1, "expect_rev": 1})
    calverbs.restore(live_in("off", out), {"rev": 1, "expect_rev": 2})
    assert CalStore(cal_file).rev() == 3 and CalStore(cal_file).read()["current_ma"] == [1000] * 6


def test_the_sign_off_is_the_playground_s_only_and_the_reads_are_free():
    rows = {v.name: v for v in verbs.rows()}
    assert rows["calrun.signoff"].gui_only == ("*",)
    assert rows["cal.status"].lease == "free"
    assert rows["calrun.restore"].drives is True
