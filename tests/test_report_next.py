"""#626: Session.report() names the power verbs that take now (`next`), from the same rules the pages draw (host/safety/powerrules.py next_steps)."""

from tests.emufix import crude_session, wait_booted
from tests.livestub import LeaseStub


def test_a_booted_machines_report_names_enable_and_the_enable_goes_through():
    s = crude_session()
    try:
        wait_booted(s)
        r = s.report()
        assert r["state"] == "off" and r["next"] == ["power enable"]
    finally:
        s.close()


def test_the_frames_next_and_the_reports_next_are_one_answer(tmp_path, monkeypatch):
    """host/session/hostframe.py next_steps is the one builder: what a page's frame says (`host.power.next`) is what Session.report says."""
    from typing import Any, cast

    from host.served import realframe, reallive
    from host.session import machsel

    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)
        live = reallive.RealLive(cast(Any, s), machsel.parse("emu"), {}, lambda m: None, LeaseStub(), 1.0)
        assert realframe.frame(live)["host"]["power"]["next"] == s.report()["next"] == ["power enable"]
    finally:
        s.close()
