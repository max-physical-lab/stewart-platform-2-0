"""#1869: a leg whose drive answers the G474's ping and whose boot fails every time is rebooted at a growing interval (host/served/reboots.py) and
named to a person, and is drivable again with nobody whenever its trouble ends (the stand-in: tests/rebootstub.py)."""

from __future__ import annotations

import logging

import numpy as np
import pytest

from host.base.fwcfg import const
from host.client import digest
from host.served import realturn
from host.served.realpowerup import FAST_PERIOD
from host.served.realreprobe import power_step
from tests.rebootstub import LEG, OTHER, Drives, handed, look, reads, waiting

UP_HEARD = const("UP_HEARD")
AT_MOST = 72.0  # s between two tries: FW_UP_HEARD doubled until it is a minute or more
LOOK = FAST_PERIOD + 1e-6  # s: what is due is found at the next look
# s a leg whose drive is there goes unreported: a ping every period, its answer within FW_NO_REPLY, a heard drive `back` for the window
ONE_LOST = 2 * const("PING_PERIOD") + const("NO_REPLY") - const("BACK_WINDOW")  # at most, one ping unanswered
TWO_LOST = 3 * const("PING_PERIOD") - const("BACK_WINDOW")  # at least, two


def gaps(m: Drives) -> np.ndarray:
    return np.diff(m.reboots())


def grew(m: Drives) -> bool:
    """Each wait between two tries was at least twice the one before, up to AT_MOST."""
    return all(gap >= min(AT_MOST, UP_HEARD * 2**k) - 1e-6 for k, gap in enumerate(gaps(m)))


def test_a_leg_whose_boot_fails_every_time_is_rebooted_after_a_wait_that_doubles_up_to_a_bound_and_never_ends():
    """The issue's probe: 100 looks were 100 reboots."""
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 600.0)
    assert m.reboots()[0] == 0.0, "the first reboot waits for nothing"
    second, *later = gaps(m)
    assert UP_HEARD <= second - m.boot_s <= UP_HEARD + 2 * LOOK, "the second meets a drive whose power-up is over"
    assert later[:4] == pytest.approx([2 * UP_HEARD, 4 * UP_HEARD, 8 * UP_HEARD, 16 * UP_HEARD], abs=LOOK)
    assert len(later[4:]) >= 6 and later[4:] == pytest.approx([AT_MOST] * len(later[4:]), abs=LOOK)


@pytest.mark.parametrize("after", [3.0, 30.0, 60.0, 3600.0])
def test_a_drive_whose_trouble_ends_is_booted_with_nobody(after):
    """It answers the ping all the while and refuses its boot until then: nothing but a boot shows that it is over."""
    m = Drives()
    s, _ = waiting(m)
    look(s, m, after)
    assert not reads(m)
    m.mend(LEG)
    look(s, m, min(after + UP_HEARD, AT_MOST) + m.boot_s + 2 * LOOK)
    assert reads(m) and not handed(s)


def test_a_ping_lost_now_and_then_neither_holds_the_tries_back_nor_hastens_them():
    """The drive is never reported for UP_HEARD without a break, and never gone for long enough to be one that restarted."""
    m, lossless = Drives(), Drives()
    s, _ = waiting(m)
    while m.t < 60.0:
        look(s, m, UP_HEARD - 2 * ONE_LOST)
        m.heard.discard(LEG)
        look(s, m, ONE_LOST)
        m.heard.add(LEG)
    look(waiting(lossless)[0], lossless, 60.0)
    assert handed(s) and gaps(m) == pytest.approx(gaps(lossless), abs=2 * ONE_LOST + LOOK)


def test_a_look_that_missed_the_leg_does_not_start_its_waits_over():
    """Looks 0.7 s apart (one unanswered command each), one in ten without the leg: two looks lie further apart than a restart takes."""
    m = Drives()
    s, _ = waiting(m)
    for n in range(430):
        if n % 10 == 5:
            m.heard.discard(LEG)
        power_step(s)
        m.heard.add(LEG)
        m.t += 0.7
    assert len(m.reboots()) >= 8 and grew(m)


def test_the_hand_over_names_the_leg_and_what_a_person_can_do_and_is_logged_once(caplog):
    m = Drives()
    s, logged = waiting(m)
    look(s, m, 2.0)
    assert not handed(s) and "power motor" not in s.waiting.why, "one failed boot is no news: the next may do"
    with caplog.at_level(logging.INFO):
        while not handed(s):
            look(s, m, FAST_PERIOD)
        assert len(m.reboots()) == 2 and "after 2 tries" in s.waiting.why
        look(s, m, 20.0)
    view = realturn.waiting_view(s)
    assert handed(s) and view is not None
    assert "leg 1: " in view["why"] and f"after {len(m.reboots())} tries" in view["why"]
    assert "the host goes on trying" in view["why"] and "power motor off" in view["why"]
    assert view["next"] == ["power motor off"]
    assert realturn.next_commands(["power reboot 1"], view, m.status().back) == ["power motor off", "power reboot 1"]
    power = {"state": "fault", "drives": ["off"] * 6, "fault": "x", "next": view["next"], "waiting": view}
    out = digest.digest({"t": 1.0, "host": {"mode": "idle", "pose": [0] * 6, "power": power}})
    assert "leg 1: " in out["waiting"]["why"] and out["next"] == ["power motor off"]
    assert [kw["legs"] for kind, kw in logged if kind == "boot_keeps_failing"] == [[LEG]]
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and "leg 1: " in errors[0]


def test_the_tries_of_a_leg_handed_over_are_not_logged_one_by_one():
    """The log keeps the last 5000 events of every kind (#657), and a drive may wait for its cable for days."""
    m = Drives(broken=(LEG, OTHER))
    m.heard.discard(OTHER)
    s, logged = waiting(m)
    look(s, m, 3.0)
    m.heard.add(OTHER)  # (the two are booted at different times: one look finds one of them, the next both)
    look(s, m, 20.0)
    assert handed(s) and handed(s, OTHER)
    before, tries = len(logged), len(m.reboots())
    look(s, m, 120.0)
    assert len(m.reboots()) > tries and logged[before:] == []


def test_the_supply_that_is_off_is_not_asked_off():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.supply = "off"
    view = realturn.waiting_view(s)
    assert handed(s) and view is not None and view["next"] == []


def test_a_drive_that_restarts_after_the_hand_over_is_booted_with_nobody_once_its_power_up_is_over():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 200.0)
    assert handed(s)
    m.heard.discard(LEG)
    look(s, m, 1.0)
    m.mend(LEG)
    m.heard.add(LEG)
    m.sent.clear()
    back = m.t
    look(s, m, UP_HEARD + 1.0)
    assert m.reboots() == [pytest.approx(back + UP_HEARD, abs=LOOK)]
    assert reads(m) and not handed(s) and "tries" not in s.waiting.why


def test_a_drive_that_restarts_and_fails_again_has_one_try_for_it_and_its_waits_go_on_growing():
    """A loose connector: a drive that came back is no leg that runs. A person sees the leg all the while."""
    m = Drives()
    s, logged = waiting(m)
    look(s, m, 20.0)
    for _ in range(3):
        m.heard.discard(LEG)
        look(s, m, 1.0)
        assert handed(s)
        m.heard.add(LEG)
        m.sent.clear()
        back = m.t
        look(s, m, 10.0)
        assert m.reboots() == [pytest.approx(back + UP_HEARD, abs=LOOK)] and handed(s)
    look(s, m, AT_MOST - 10.0)
    assert len(m.reboots()) == 1, "seven tries by now: the wait is the longest"
    assert [kind for kind, _ in logged].count("boot_keeps_failing") == 1


def test_a_drive_that_restarts_at_every_boot_is_not_booted_at_every_return():
    """The boot itself brings it down (its supply gives way): its return is the last try's own doing, no news."""
    m = Drives()
    s, _ = waiting(m)
    while m.t < 200.0:
        since = m.t - m.reboots()[-1] if m.reboots() else 0.0
        (m.heard.discard if 0.5 < since < 2.0 else m.heard.add)(LEG)
        look(s, m, FAST_PERIOD)
    assert handed(s) and len(m.reboots()) >= 6 and grew(m)


def test_a_drive_that_goes_away_in_its_boot_is_booted_when_it_returns():
    m = Drives()
    s, _ = waiting(m)
    while len(m.reboots()) < 2:
        look(s, m, FAST_PERIOD)
    m.heard.discard(LEG)
    look(s, m, 10.0)
    assert len(m.reboots()) == 2 and not handed(s), "nothing answers: the wait says that"
    m.mend(LEG)
    m.heard.add(LEG)
    look(s, m, UP_HEARD + 1.0)
    assert len(m.reboots()) == 3 and reads(m)


@pytest.mark.parametrize("boot_s", [0.8, 3.9, 4.5, 6.0, 7.7])
def test_a_boot_that_takes_long_is_no_drive_that_went_away(boot_s):
    """Up to FW_MPWR_UP_S for the first answer, FW_UP_HEARD and FW_UP_READY of a power-up, then the misses: the leg is not reported meanwhile."""
    m = Drives()
    m.boot_s = boot_s
    s, _ = waiting(m)
    look(s, m, 300.0)
    assert gaps(m)[0] - boot_s >= UP_HEARD - 1e-6 and len(m.reboots()) >= 7 and grew(m)


@pytest.mark.parametrize("unheard, tries", [(ONE_LOST, 0), (TWO_LOST, 1)])
def test_two_unanswered_pings_are_a_drive_that_restarted_and_one_is_not(unheard, tries):
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 20.0)
    m.heard.discard(LEG)
    look(s, m, unheard)
    m.heard.add(LEG)
    m.sent.clear()
    look(s, m, UP_HEARD + LOOK)
    assert len(m.reboots()) == tries


def test_the_second_try_waits_out_the_power_up_of_a_drive_that_restarted():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 1.0)
    m.heard.discard(LEG)
    look(s, m, 1.0)
    m.heard.add(LEG)
    again = m.t
    look(s, m, 10.0)
    assert m.reboots()[1] - again >= UP_HEARD - 1e-6


def test_a_boot_the_g474_makes_itself_starts_the_intervals_over():
    """`power motor on` or a G474 reset: every drive restarts, and the G474 boots them all."""
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.state = "booting"
    look(s, m, 0.2)
    assert not handed(s)
    m.state = "fault"
    m.sent.clear()
    after = m.t
    look(s, m, 10.0)
    assert m.reboots()[0] == pytest.approx(after) and gaps(m)[0] < 2 * UP_HEARD and handed(s)


def test_a_persons_reboot_starts_the_intervals_over():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.sent.clear()
    s.send_power("reboot", LEG)
    assert not handed(s)
    look(s, m, 10.0)
    assert gaps(m)[0] <= m.boot_s + LOOK and gaps(m)[1] < 2 * UP_HEARD and handed(s)


def test_a_persons_reboot_of_one_leg_leaves_what_is_known_of_another():
    m = Drives(broken=(LEG, OTHER))
    s, _ = waiting(m)
    look(s, m, 10.0)
    s.send_power("reboot", LEG)
    assert not handed(s) and handed(s, OTHER)


def test_a_persons_reboot_the_g474_refuses_starts_nothing_over():
    m = Drives()
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.refuses["reboot"] = "reboot: not while enabling (off or fault only)"
    with pytest.raises(ValueError):
        s.send_power("reboot", LEG)
    assert handed(s)


def test_a_leg_handed_over_does_not_hold_back_another():
    m = Drives(broken=(LEG, OTHER))
    m.heard.discard(OTHER)
    s, _ = waiting(m)
    look(s, m, 10.0)
    assert handed(s) and not handed(s, OTHER) and m.reboots(OTHER) == []
    m.mend(OTHER)
    m.heard.add(OTHER)
    look(s, m, 1.0)
    assert len(m.reboots(OTHER)) == 1 and reads(m, OTHER) and handed(s)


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
