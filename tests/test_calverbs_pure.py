"""The calibration verbs (host/calrun/calwrites.py), pure: a calibration file in a temporary directory (SP2_CALIBRATION), no hub, no link.

cal.* reads are free; calrun.restore is off-only and at the rev the page saw. The status
document's keys are pinned here (its golden shape)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host.cal import calib as calibio
from host.calrun import calreads, calwrites
from host.contract import verbs
from host.served import realcmd
from host.cal.calstore import CalStore
from tests import calfixtures
from tests.livestub import live_stub, session_stub, stops_for

cal_file = calfixtures.cal_file  # the shared calibration-file fixture (tests/calfixtures.py)


def live_in(state: str, out: list, cal=None):
    """A live for the verbs: the session's machine in `state`, and `cal` (the calibration the session holds: restore adopts into it)."""
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state=state))
    live = live_stub(spec=SimpleNamespace(kind="real"), session=session_stub(machine=machine, calib=cal), _out=out.append, crank=None, vision=None)
    live.stops = stops_for(live)  # the Stop admission the restore's commit reads (a real one, as RealLive builds it)
    live.admitted_epoch = lambda: live.stops.epoch
    return live


def test_status_has_the_golden_keys(cal_file):
    doc = calreads.status()
    assert set(doc) == {
        "path",
        "rev",
        "legmap",
        "sign_keys",
        "zero",
        "zeros",
        "turns",
        "current_ma",
        "trim_pending",
        "pending",
        "imu",
        "history",
        "missing",
        "blocks",
        "info",
    }  # no sign-off (11-30)
    assert doc["rev"] == 1 and doc["turns"] == [0, 1, -2, 0, 0, 3]
    assert doc["missing"] == [] and doc["blocks"] == [], "the fixture has every part: nothing missing, nothing blocked"
    assert doc["imu"] is None, "no imu section: nothing to show"


def test_status_shows_how_crooked_the_stored_imu_sits(cal_file):
    import numpy as np
    from scipy.spatial.transform import Rotation

    from core.rig import rig_of
    from host.cal import imucal
    from host.sense import imumount as IM

    A_cad = IM.candidates(IM.plate_frame(rig=rig_of()))[IM.FRAME]
    A = A_cad @ Rotation.from_rotvec(np.radians([0.0, 1.0, 0.0])).as_matrix()  # the board turned 1° about its own y
    sec = {"A": A.tolist(), "accel": {"k": [1, 1, 1], "bias_g": [0, 0, 0]}, "level_rad": np.radians([1.0, -0.5]).tolist(), "source": "t", "at": "now"}
    CalStore(cal_file).update(imucal.ACTOR, "test", lambda d: d.update({imucal.KEY: sec}))
    got = calreads.status()["imu"]
    assert np.hypot(got["board_deg"][0], got["board_deg"][1]) == pytest.approx(1.0, abs=1e-6) and got["normal_lean_deg"] == pytest.approx(1.0, abs=1e-6)
    assert got["base_level_deg"] == pytest.approx([1.0, -0.5]) and got["board_sd_deg"] is None  # (a section saved before the identification: no sds)
    fresh = got["fresh"]
    assert (
        not fresh["stale"] and fresh["changed_after"] == [] and fresh["fitted_at_rev"] == calreads.status()["rev"] and fresh["age_s"] is None
    )  # (no `at` time: no age)
    CalStore(cal_file).update("host:save", "a re-zero after the fit", lambda d: d.update(zero=[0.1] * 6))
    later = calreads.status()["imu"]["fresh"]
    assert later["stale"] and later["changed_after"][0]["keys"] == ["zero"] and later["fitted_at_rev"] == fresh["fitted_at_rev"]


def test_history_lists_the_revs_and_refuses_a_limit_out_of_range(cal_file):
    CalStore(cal_file).update("host:save", "a second rev", lambda d: d.update(current_ma=[1100] * 6))
    rows = calreads.history(50)
    assert [r["rev"] for r in rows] == [1, 2] and rows[-1]["reason"] == "a second rev"
    with pytest.raises(ValueError, match="limit"):
        calreads.history(0)


def test_diff_gives_the_old_and_new_of_each_changed_key(cal_file):
    CalStore(cal_file).update("host:save", "current", lambda d: d.update(current_ma=[1100] * 6))
    got = calreads.diff(1, 2)
    assert (got["from"], got["to"]) == (1, 2) and got["changed"]["current_ma"] == {"from": [1000] * 6, "to": [1100] * 6}
    assert not {"rev", "write", "host_writes"} & set(got["changed"])  # (the write's own stamps: the history row says them)
    row = calreads.history(50)[-1]
    assert row["changed"]["current_ma"] == {"from": [1000] * 6, "to": [1100] * 6}  # (a short value needs no `cal diff`)


def test_a_read_answers_the_page_with_its_id_and_ok(cal_file):
    out: list = []
    msg = {"type": "cal", "action": "status", "id": "abc"}
    handler = verbs.handler_for(realcmd.REAL_HANDLERS, msg)
    assert handler is not None
    handler(live_in("off", out, calibio.load(cal_file)), 7, msg)  # (status reads the calibration the session holds)
    assert out[0]["type"] == "cal" and out[0]["ok"] is True and out[0]["id"] == "abc" and out[0]["to"] == 7
    assert out[0]["data"]["rev"] == 1


def test_restore_is_off_only_and_at_the_rev_the_page_saw(cal_file):
    CalStore(cal_file).update("host:save", "a second rev", lambda d: d.update(current_ma=[1100] * 6))
    out: list = []
    held = calibio.load(cal_file)  # (the calibration the session holds: restore adopts the file's rev into it)
    with pytest.raises(ValueError, match="not off"):
        calwrites.restore(live_in("on", out, held), {"rev": 1, "expect_rev": 2})
    with pytest.raises(ValueError, match="reload"):
        calwrites.restore(live_in("off", out, held), {"rev": 1, "expect_rev": 1})
    calwrites.restore(live_in("off", out, held), {"rev": 1, "expect_rev": 2})
    assert CalStore(cal_file).rev() == 3 and CalStore(cal_file).read()["current_ma"] == [1000] * 6


class _OffMachine:
    """RealMachine's calibration surface with the drives off: `set_calib` is the one owner of the file's keys and of the CONFIG the link expects (#525)."""

    def __init__(self, cal):
        self.calib, self.expect = cal, cal.config().crc

    def status(self):
        return SimpleNamespace(state="off")

    def set_calib(self, new):
        self.calib, self.expect = new, new.config().crc


def test_restore_sends_the_restored_config_to_the_off_board(cal_file):
    """#525: a restore that changes current_ma must move the CRC the link expects, as current's publish does; a second copy of the memory is not enough."""
    CalStore(cal_file).update("host:save", "a second rev", lambda d: d.update(current_ma=[1100] * 6))
    held = calibio.load(cal_file)
    board = _OffMachine(held)
    live = live_in("off", [], held)
    live.session.machine = board
    before = board.expect
    calwrites.restore(live, {"rev": 1, "expect_rev": 2})
    assert board.expect == calibio.load(cal_file).config().crc != before
    assert board.calib.config().crc == board.expect


def test_the_reads_are_free_and_there_is_no_sign_off():
    rows = {v.name: v for v in verbs.rows()}
    assert "calrun.signoff" not in rows
    assert rows["cal.status"].lease == "free"
    assert rows["calrun.restore"].drives is True
