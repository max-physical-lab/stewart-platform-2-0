"""#1869: the tries of a leg (host/served/reboots.py) when the G474 does not take what the reboot needs: a Release refused while another leg's boot
failed, a reboot refused or unanswered, a whole turn that comes from the camera (the stand-in: tests/rebootstub.py)."""

from __future__ import annotations

import numpy as np
import pytest

from host.base.fwcfg import const
from host.served import realturn
from host.served.realpowerup import FAST_PERIOD
from host.served.realreprobe import power_step
from tests.rebootstub import LEG, OTHER, Drives, handed, look, reads, waiting


def test_a_drive_found_enabled_is_released_for_a_reboot_only():
    """The release lets every drive go, so a look that reboots nothing releases nothing: the drive keeps holding."""
    m = Drives(broken=(), enabled=(LEG,))
    s, _ = waiting(m)
    look(s, m, 30.0)
    assert m.count("release") == len(m.reboots()) < 10 and handed(s) and m.on == {LEG}


def test_a_release_refused_beside_a_leg_whose_boot_fails_ends_in_the_hand_over_of_both():
    """Each look failed on that release, said nothing new and never came to the leg whose reboot could end it."""
    m = Drives(enabled=(OTHER,), unbooted=(LEG,))
    s, logged = waiting(m)
    look(s, m, FAST_PERIOD)
    assert m.reboots(LEG) == [0.0], "the leg that needs no release is rebooted at once"
    look(s, m, 20.0)
    assert [kw["legs"] for kind, kw in logged if kind == "reprobe_refused"] == [[OTHER], [OTHER]]
    assert handed(s, LEG) and handed(s, OTHER) and "no origins" in s.waiting.why
    assert m.reboots(OTHER) == [] and 2 < m.count("release") < 6, "the drive may mend: both are still tried"


def test_a_leg_whose_release_another_held_up_is_booted_once_that_one_reads():
    """Its tries went on releases refused for the other's sake: what refused them is gone, so it is not left to wait for its next one."""
    m = Drives(enabled=(OTHER,), unbooted=(LEG,))
    s, _ = waiting(m)
    look(s, m, 20.0)
    assert handed(s, LEG) and handed(s, OTHER)
    m.heard.discard(LEG)
    look(s, m, 1.0)
    m.mend(LEG)
    m.enabled.clear()
    m.heard.add(LEG)
    look(s, m, const("UP_HEARD") + 1.0)
    assert reads(m, LEG) and reads(m, OTHER) and len(m.reboots(OTHER)) == 1


def test_a_leg_found_enabled_again_after_its_release_is_taken_is_tried_at_once_and_stays_handed_over():
    m = Drives(enabled=(OTHER,), unbooted=(LEG,))
    s, logged = waiting(m)
    look(s, m, 20.0)
    assert "no origins" in s.waiting.why
    m.heard.discard(LEG)
    look(s, m, 1.0)
    m.mend(LEG)
    m.heard.add(LEG)
    look(s, m, 20.0)
    assert reads(m, LEG) and m.reboots(OTHER)[0] - m.reboots(LEG)[-1] < 1.0 and handed(s, OTHER)
    assert "leg 4: no crank angle after" in s.waiting.why and "no origins" not in s.waiting.why
    assert [OTHER in kw["legs"] for kind, kw in logged if kind == "boot_keeps_failing"].count(True) == 1


def test_a_leg_booted_late_beside_a_refused_one_is_no_hand_over_before_its_new_try():
    m = Drives(enabled=(OTHER,), unbooted=(LEG,))
    s, logged = waiting(m)
    while m.count("release") < 2:
        look(s, m, FAST_PERIOD)
    m.mend(LEG)
    m.enabled.clear()
    s.turns.boots.forget(LEG)
    look(s, m, 1.0)
    assert reads(m, LEG) and reads(m, OTHER)
    assert [kind for kind, _ in logged].count("boot_keeps_failing") == 0


def test_a_leg_that_reads_hastens_no_try_of_one_whose_own_boot_fails():
    m = Drives(broken=(LEG, OTHER))
    m.heard.discard(OTHER)
    s, _ = waiting(m)
    look(s, m, 10.0)
    m.mend(OTHER)
    m.heard.add(OTHER)
    look(s, m, 10.0)
    assert reads(m, OTHER) and handed(s, LEG)
    assert np.all(np.diff(m.reboots(LEG))[1:] >= 2 * const("UP_HEARD") - 1e-6)


@pytest.mark.parametrize("mends", [True, False])
def test_a_leg_whose_new_q_ref_waits_for_a_refused_release_lets_the_other_be_rebooted(monkeypatch, mends):
    """The camera has the ambiguous leg's whole turn, and the G474 takes it with the drives off only: that release is refused until the other leg booted."""
    m = Drives(named=(OTHER,), unbooted=(LEG,))
    if mends:
        m.mend(LEG)
    s, _ = waiting(m)
    s.turns.applied[OTHER] = 0.8
    monkeypatch.setattr(realturn, "camera_crank", lambda _s: np.where(np.arange(6) == OTHER, 0.82, 0.1))
    look(s, m, 20.0)
    if mends:
        assert [list(c) for c in m.configs] == [[OTHER]] and reads(m, LEG) and reads(m, OTHER)
    else:
        assert m.configs == [] and len(m.reboots(LEG)) >= 2 and handed(s, LEG)
        assert "leg 4: its whole turn is not sent" in s.waiting.why and "no origins" in s.waiting.why


def test_a_leg_between_two_tries_that_is_named_during_a_release_is_rebooted_with_its_q_ref(monkeypatch):
    """Its last boot ended in an ambiguous origin and the HEALTH that says so comes during another leg's release: the act-time read (#1419) finds it.
    Its q_ref is taken by the reboot that follows it, which is not one of the wait's own tries."""
    m = Drives(broken=(LEG,), enabled=(OTHER,))
    m.heard.discard(OTHER)
    s, _ = waiting(m)
    look(s, m, 10.0)
    assert handed(s)
    tries = len(m.reboots())
    s.turns.applied[LEG] = 0.8
    monkeypatch.setattr(realturn, "camera_crank", lambda _s: np.where(np.arange(6) == LEG, 0.82, 0.1))
    take = m.power

    def power(action, leg=None):
        take(action, leg)
        if action == "release":
            m.named = {LEG}

    monkeypatch.setattr(m, "power", power)
    m.unbooted.clear()
    m.heard.add(OTHER)
    look(s, m, FAST_PERIOD)
    assert [list(c) for c in m.configs] == [[LEG]] and len(m.reboots()) == tries + 1


def test_drives_that_do_not_go_off_are_a_round_of_release_and_stop_a_try_not_one_a_look(monkeypatch):
    m = Drives(broken=(), enabled=(LEG,))
    s, _ = waiting(m)
    take = m.power

    def power(action, leg=None):
        take(action, leg)
        m.on, m.state = {LEG}, "fault"

    monkeypatch.setattr(m, "power", power)
    look(s, m, 30.0)
    assert m.count("release") == 2 * m.count("stop") and 2 < m.count("stop") < 8 and m.reboots() == []
    assert handed(s) and "did not go off" in s.waiting.why


def test_a_reboot_the_g474_refuses_is_a_try_and_its_words_are_said():
    m = Drives()
    m.refuses["reboot"] = "reboot: leg 1 is not disabled"
    s, _ = waiting(m)
    look(s, m, 20.0)
    assert np.all(np.diff(m.reboots()) >= const("UP_HEARD") - 1e-6) and handed(s) and "not disabled" in s.waiting.why


def test_a_leg_whose_drive_restarts_after_its_refused_tries_has_a_new_try_before_it_is_handed_over():
    m = Drives()
    m.refuses["reboot"] = "reboot: leg 1 is not disabled"
    s, logged = waiting(m)
    while len(m.reboots()) < 2:
        look(s, m, FAST_PERIOD)
    m.heard.discard(LEG)
    look(s, m, 1.0)
    m.refuses.clear()
    m.mend(LEG)
    m.heard.add(LEG)
    look(s, m, const("UP_HEARD") + 1.0)
    assert reads(m) and len(m.reboots()) == 3
    assert [kind for kind, _ in logged].count("boot_keeps_failing") == 0


def test_the_refusal_of_a_g474_without_the_heartbeat_reaches_the_powerup():
    """Nothing is counted for such a G474, so nothing would ever name the leg: the look fails, and the Powerup says why (realpowerup.py look)."""
    m = Drives()
    m.heartbeat = False
    m.refuses["reboot"] = "reboot: leg 1 is not disabled"
    s, _ = waiting(m)
    with pytest.raises(ValueError, match="not disabled"):
        power_step(s)


def test_a_reboot_the_g474_does_not_answer_is_no_try():
    """Nothing says the drive was asked: the link's own trouble does not use up the leg's tries."""
    m = Drives()
    m.deaf = True
    s, _ = waiting(m)
    look(s, m, 5.0)
    assert "no reply" in s.waiting.why and not handed(s)
    m.deaf = False
    m.mend(LEG)
    m.sent.clear()
    look(s, m, 1.0)
    assert len(m.reboots()) == 1 and reads(m)


def test_a_leg_named_ambiguous_after_its_tries_is_the_cameras_not_a_failed_boot(monkeypatch):
    """Its boot ended (fw_boot.c: an ambiguous origin is a boot that is done): the reboot that takes its new q_ref is not held back."""
    m = Drives()
    s, _ = waiting(m)
    while len(m.reboots()) < 2:
        look(s, m, FAST_PERIOD)
    m.named = {LEG}
    look(s, m, 10.0)
    assert not handed(s) and len(m.reboots()) == 2 and "tries" not in s.waiting.why
    s.turns.applied[LEG] = 0.8
    m.state = "off"
    monkeypatch.setattr(realturn, "camera_crank", lambda _s: np.where(np.arange(6) == LEG, 0.82, 0.1))
    look(s, m, 2.0)
    assert [list(c) for c in m.configs] == [[LEG]] and len(m.reboots()) == 3
