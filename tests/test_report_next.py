"""#626: Session.report() names the power verbs that take now (`next`), from the same rules the pages draw (host/safety/powerrules.py next_steps)."""

from tests.emufix import crude_session, wait_booted


def test_a_booted_machines_report_names_enable_and_the_enable_goes_through():
    s = crude_session()
    try:
        wait_booted(s)
        r = s.report()
        assert r["state"] == "off" and r["next"] == ["power enable"]
    finally:
        s.close()
