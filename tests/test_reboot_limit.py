"""#1869: a leg whose drive answers the G474's ping and whose boot fails every time is rebooted as often as a reboot can help
(host/served/reboots.py), then handed to a person by name, while a drive that restarts is still picked up with nobody (the stand-in:
tests/rebootstub.py)."""

from __future__ import annotations

import logging

import pytest

from host.base.fwcfg import const
from host.client import digest
from host.served import realturn
from host.served.realpowerup import FAST_PERIOD
from tests.rebootstub import LEG, OTHER, Drives, handed, look, reads, waiting

UP_HEARD = const("UP_HEARD")
# s a leg whose drive is there goes unreported: a ping every period, its answer within FW_NO_REPLY, a heard drive `back` for the window
ONE_LOST = 2 * const("PING_PERIOD") + const("NO_REPLY") - const("BACK_WINDOW")  # at most, one ping unanswered
TWO_LOST = 3 * const("PING_PERIOD") - const("BACK_WINDOW")  # at least, two


def test_a_leg_whose_boot_fails_every_time_is_rebooted_twice_the_second_time_on_a_settled_drive():
    """The issue's probe: 100 looks were 100 reboots."""
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 100 * FAST_PERIOD)
    first, second = m.reboots()
    assert first == 0.0, "the first reboot waits for nothing"
    back = first + m.boot_s
    assert UP_HEARD <= second - back <= UP_HEARD + 2 * FAST_PERIOD, "the second meets a drive whose power-up is over"


def test_the_hand_over_names_the_leg_and_what_a_person_can_do_and_is_logged_once(caplog):
    m = Drives()
    s, logged = waiting(m)
    look(s, m, 2.0)
    assert not handed(s) and "power motor" not in s.waiting.why, "a reboot is still to come"
    with caplog.at_level(logging.INFO):
        look(s, m, 20.0)
    view = realturn.waiting_view(s)
    assert handed(s) and view is not None
    assert "leg 1: " in view["why"] and "2 tries" in view["why"] and "power motor off" in view["why"]
    assert view["next"] == ["power motor off"]
    assert realturn.next_commands(["power reboot 1"], view, m.status().back) == ["power motor off", "power reboot 1"]
    power = {"state": "fault", "drives": ["off"] * 6, "fault": "x", "next": view["next"], "waiting": view}
    out = digest.digest({"t": 1.0, "host": {"mode": "idle", "pose": [0] * 6, "power": power}})
    assert "leg 1: " in out["waiting"]["why"] and out["next"] == ["power motor off"]
    assert [kw["legs"] for kind, kw in logged if kind == "reboot_gave_up"] == [[LEG]]
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and "leg 1: " in errors[0]


def test_the_supply_that_is_off_is_not_asked_off():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.supply = "off"
    view = realturn.waiting_view(s)
    assert handed(s) and view is not None and view["next"] == []


def test_a_drive_that_restarts_after_the_hand_over_is_booted_with_nobody():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    assert handed(s)
    m.heard.discard(LEG)
    look(s, m, 1.0)
    m.mend(LEG)
    m.heard.add(LEG)
    m.sent.clear()
    back = m.t
    look(s, m, 1.0)
    assert m.reboots() == [pytest.approx(back)], "booted at the first look that hears it"
    assert reads(m) and not handed(s) and "tries" not in s.waiting.why


def test_a_drive_that_restarts_and_fails_again_is_tried_again_and_stays_handed_over():
    """A loose connector: every return is a drive that restarted, so it gets its reboots, and a person sees the leg all the while."""
    m = Drives()
    s, logged = waiting(m)
    look(s, m, 10.0)
    for _ in range(3):
        m.heard.discard(LEG)
        look(s, m, 1.0)
        assert handed(s)
        m.heard.add(LEG)
        m.sent.clear()
        look(s, m, 10.0)
        assert len(m.reboots()) == 2 and handed(s)
    assert [kind for kind, _ in logged].count("reboot_gave_up") == 1


def test_a_drive_that_goes_away_in_its_last_boot_is_booted_when_it_returns():
    m = Drives()
    s, _ = waiting(m)
    while len(m.reboots()) < 2:
        look(s, m, FAST_PERIOD)
    m.heard.discard(LEG)
    look(s, m, 10.0)
    assert len(m.reboots()) == 2 and handed(s)
    m.mend(LEG)
    m.heard.add(LEG)
    look(s, m, 1.0)
    assert len(m.reboots()) == 3 and reads(m)


@pytest.mark.parametrize("boot_s", [0.8, 3.9])
def test_a_boot_of_our_own_that_takes_long_is_no_drive_that_went_away(boot_s):
    """Up to FW_MPWR_UP_S of a power-up waited out again, then the misses of a drive that does not answer: the leg is not reported meanwhile."""
    m = Drives()
    m.boot_s = boot_s
    s, _ = waiting(m)
    look(s, m, 40.0)
    assert len(m.reboots()) == 2


def test_one_unanswered_ping_is_no_drive_that_restarted():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    for _ in range(5):
        m.heard.discard(LEG)
        look(s, m, ONE_LOST)
        m.heard.add(LEG)
        look(s, m, 5.0)
    assert len(m.reboots()) == 2


def test_two_unanswered_pings_are_a_drive_that_restarted():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.heard.discard(LEG)
    look(s, m, TWO_LOST - FAST_PERIOD)
    m.heard.add(LEG)
    look(s, m, FAST_PERIOD)
    assert len(m.reboots()) == 3


def test_the_steady_time_starts_again_when_the_drive_is_not_heard():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 2.0)
    m.heard.discard(LEG)
    look(s, m, 0.3)
    m.heard.add(LEG)
    again = m.t
    look(s, m, 10.0)
    assert m.reboots()[1] - again >= UP_HEARD


def test_a_boot_the_g474_makes_itself_starts_the_count_over():
    """`power motor on` or a G474 reset: every drive restarts, and the G474 boots them all."""
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.state = "booting"
    look(s, m, 0.2)
    assert not handed(s)
    m.state = "fault"
    m.sent.clear()
    look(s, m, 10.0)
    assert len(m.reboots()) == 2 and handed(s)


def test_a_persons_reboot_starts_the_count_over():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.sent.clear()
    s.send_power("reboot", LEG)
    assert not handed(s)
    look(s, m, 10.0)
    assert len(m.reboots()) == 3 and handed(s)


def test_a_persons_reboot_the_g474_refuses_starts_nothing_over():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.refuses["reboot"] = "reboot: not while enabling (off or fault only)"
    with pytest.raises(ValueError):
        s.send_power("reboot", LEG)
    assert handed(s)


def test_a_leg_the_wait_gave_up_on_does_not_hold_back_another():
    m = Drives(broken=(LEG, OTHER))
    m.heard.discard(OTHER)
    s, _ = waiting(m)
    look(s, m, 10.0)
    assert handed(s) and not handed(s, OTHER) and m.reboots(OTHER) == []
    m.mend(OTHER)
    m.heard.add(OTHER)
    look(s, m, 1.0)
    assert len(m.reboots(OTHER)) == 1 and reads(m, OTHER) and len(m.reboots()) == 2


def test_two_legs_with_one_reason_are_one_line():
    m = Drives(broken=(LEG, OTHER))
    s, _ = waiting(m)
    look(s, m, 10.0)
    assert "legs 1, 4: " in s.waiting.why and s.waiting.why.count("no crank angle") == 1
    view = realturn.waiting_view(s)
    assert view is not None and {view["turns"][k] for k in ("1", "4")} == {"boot failed: see why"}


def test_a_g474_without_the_heartbeat_is_asked_at_every_look():
    """Its answer to a reboot is the only sign that a drive is back."""
    m = Drives()
    m.heartbeat = False
    s, _ = waiting(m)
    look(s, m, 10.0)
    assert len(m.reboots()) == 100 and not handed(s)
