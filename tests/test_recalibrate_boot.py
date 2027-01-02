"""`calrun.recalibrate` on a machine with a leg that gives no angle (host/served/recalibrate.py `_boot_silent`): the leg is let go and booted again while the
job waits, and an end without it says why. On the simulated machine of tests/test_recalibrate.py (World)."""

from __future__ import annotations

import pytest

from host.base.machines import QOK_ALL
from hwc.motor.linkvocab import LinkError, Unanswered
from host.served import reboots, recalibrate
from host.served.realreprobe import Waiting
from host.session.ready import NotReady
from tests.test_recalibrate import World


@pytest.mark.parametrize("state", ["off", "stopped"])
def test_a_leg_with_no_angle_is_booted_again_before_the_photo(monkeypatch, state):
    w = World(monkeypatch, state=state)
    w.machine.qok = QOK_ALL & ~(1 << 2)
    assert w.run()["ok"]
    assert w.boots == 1


def test_a_leg_the_wait_left_to_a_person_is_booted_again(monkeypatch):
    """#1869: its reboots are used up, and Calibrate is that person."""
    w = World(monkeypatch)
    boots, now = w.session.turns.boots, w.session.clock.now()
    for _ in range(reboots.TRIES):
        boots.tried(2, now)
    assert not boots.due(2, now)
    w.machine.qok = QOK_ALL & ~(1 << 2)
    reprobe, due = w.session.reprobe, []
    w.session.reprobe = lambda: (due.append(boots.due(2, now)), reprobe())
    assert w.run()["ok"] and due == [True]


def test_a_leg_that_stays_silent_ends_it_naming_the_leg(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers = QOK_ALL & ~(1 << 2), False
    got = w.run()
    assert got["code"] == "no_leg" and "[2]" in got["why"]
    assert w.live.vision.calls == 0 and w.moves == []
    assert w.boots == 1  # (this G474 reports no drive back, so no try is counted or paced: it is asked the once)


def test_a_leg_the_g474_refused_to_boot_ends_it_with_the_g474s_words(monkeypatch):
    """#1913: the job ended on the leg's number alone, though the host had the reason."""
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2 | 1 << 4), False, (2, 4)
    boots, turns = w.session.turns.boots, w.session.turns
    w.session.reprobe = lambda: boots.tried(2, w.session.clock.now(), "reboot: the drive holds torque")
    turns.refused[4] = "leg 4: no fresh trusted camera pose"
    got = w.run()
    assert got["code"] == "no_leg" and "[2, 4]" in got["why"]
    assert "leg 2: reboot: the drive holds torque" in got["why"]
    assert "leg 4: no fresh trusted camera pose" in got["why"]


def test_the_end_gives_no_reason_for_a_leg_that_reads_or_whose_boot_was_taken(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    boots, turns = w.session.turns.boots, w.session.turns
    w.session.reprobe = lambda: boots.tried(2, w.session.clock.now())
    turns.refused[4] = "leg 4: no fresh trusted camera pose"  # (it reads by now)
    assert w.run()["why"] == "legs [2] give no angle"


def test_a_leg_the_g474_did_not_boot_at_once_is_tried_again_while_the_job_waits(monkeypatch):
    """#1913: one refused try, and a leg that the next one would have brought back ended the job."""
    w = World(monkeypatch)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    reprobe = w.session.reprobe

    def second_try_answers():
        w.answers = w.boots > 0
        return reprobe()

    w.session.reprobe = second_try_answers
    assert w.run()["ok"] and w.boots == 2


UNANSWERED = "power reboot: no reply while the link is up"


@pytest.mark.parametrize("lost", [1, 2], ids=["the first try", "a later try"])
def test_a_boot_the_g474_did_not_answer_is_tried_again_while_the_job_waits(monkeypatch, lost):
    """A waiting session's look goes on after it (host/served/realreprobe.py power_step); the job ended as `failed`."""
    w = World(monkeypatch)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    reprobe = w.session.reprobe

    def one_goes_unanswered():
        if w.boots + 1 == lost:
            w.boots += 1
            raise NotReady(UNANSWERED, [2])
        w.answers = w.boots >= lost
        return reprobe()

    w.session.reprobe = one_goes_unanswered
    assert w.run()["ok"] and w.boots == lost + 1


@pytest.mark.parametrize("error", [NotReady(UNANSWERED, [2]), Unanswered(UNANSWERED)], ids=["reboot", "release"])
def test_a_g474_that_never_answers_a_boot_ends_the_job_with_that_reason(monkeypatch, error):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.back = QOK_ALL & ~(1 << 2), (2,)

    def unanswered():
        raise error

    w.session.reprobe = unanswered
    got = w.run()
    assert got["code"] == "no_leg" and "[2]" in got["why"] and UNANSWERED in got["why"]


def test_a_lost_reply_is_not_the_reason_once_a_later_try_was_answered(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    reprobe = w.session.reprobe

    def first_goes_unanswered():
        if w.boots == 0:
            w.boots += 1
            raise NotReady(UNANSWERED, [2])
        return reprobe()

    w.session.reprobe = first_goes_unanswered
    assert w.run()["why"] == "legs [2] give no angle" and w.boots > 1


@pytest.mark.parametrize(
    "error, back",
    [(LinkError("the link dropped"), (2,)), (NotReady(UNANSWERED, [2]), None)],
    ids=["the link is gone", "a G474 that reports no drive back"],
)
def test_a_boot_that_no_later_try_can_follow_ends_the_job_at_once(monkeypatch, error, back):
    w = World(monkeypatch)
    w.machine.qok, w.back = QOK_ALL & ~(1 << 2), back

    def failed():
        w.boots += 1
        raise error

    w.session.reprobe = failed
    assert w.run()["code"] == "failed" and w.boots == 1


def test_a_waiting_sessions_own_looks_try_its_legs_again_not_the_job(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    w.session.waiting = Waiting([2], "the motor power is off", None, True)
    assert w.run()["code"] == "no_leg" and w.boots == 1
