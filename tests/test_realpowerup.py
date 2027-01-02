"""A connected G474 whose drives give no read (the 24 V motor power is off) waits and recovers by itself (12-07): host/served/realreprobe.py `power_step`,
host/served/realpowerup.py `Powerup`, the refusals while it waits (host/served/realsession.py), and a reboot the G474 does not answer (host/rtclient/machine.py: no link loss). Fakes only; the whole stack with the emulated G474 is tests/test_realpowerup_emu.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from hwc.serve.refused import Refused
from host.link.calmodel import IDENTITY
from hwc.motor.clock import Clock
from hwc.motor.linkvocab import LinkError, Unanswered
from hwc.motor.eventlog import EventLog
from hwc.motor.linkvocab import Status
from host.rtclient.machine import RtMachine
from host.safety import powerview
from host.safety.powerrules import View
from host.served import realpowerup, realturn
from host.served.realpowerup import Powerup
from host.served.realreprobe import Waiting, power_step
from host.served.realsession import Session
from host.session.ready import NotReady
from hwc.serve.machine.reading import Reading
from tests.fake_g474 import FakeG474
from tests.livestub import host_stub, live_stub, resting_machine, session_stub
from tests.rtstub import daemon_binary
from tests.waiting import holds_within, wait_until
from host.base.machines import QOK_ALL

NAN = float("nan")
LEGS = list(range(6))


def _s(waiting: Waiting | None, reprobe, st: Status | None = None, keeper: bool = True, enc: Any = "enc") -> Any:
    """A session stand-in for power_step: `reprobe` is what the reprobe does; the status is what the legs read after it."""
    started: list = []
    log: list = []
    sent: list = []
    st = st or Status(np.zeros(6), np.zeros(6), state="off", drives=("off",) * 6, fault=None)
    host = SimpleNamespace(enc=Reading(*np.zeros((3, 6))) if enc else None)
    s = session_stub(
        waiting=waiting,
        reprobe=reprobe,
        machine=SimpleNamespace(
            status=lambda: st, lost=None, power=lambda action, leg=None: sent.append(action), health=lambda: []
        ),
        host=host,
        keeper=object() if keeper else None,
        turns=realturn.Turns(),
        start_keeper=lambda *a: started.append(a),
        log=SimpleNamespace(add=lambda kind, **kw: log.append((kind, kw))),
        started=started,
        sent=sent,
        logged=log,
    )
    return s


FINISH = ("calib", 7, False)


def test_a_look_at_drives_that_still_give_no_read_keeps_the_session_waiting():
    def reprobe():
        raise NotReady("power reboot: no reply to command 3; legs [0, 1, 2, 3, 4, 5] give no read", LEGS)

    s = _s(Waiting(LEGS, "first", FINISH), reprobe)
    assert power_step(s) is False
    assert (
        s.waiting is not None
        and s.waiting.legs == LEGS
        and "no reply to command 3" in s.waiting.why
        and s.started == []
    )  # (the keeper waits for the reads)


def test_the_look_that_finds_every_leg_reading_finishes_the_open():
    s = _s(Waiting(LEGS, "first", FINISH), lambda: LEGS)
    assert power_step(s) is True
    assert (
        s.waiting is None and s.started == [FINISH] and [k for k, _ in s.logged] == ["drives_ready"]
    )  # (the keeper: what the open did after ready)


def test_the_fault_the_silent_legs_left_is_settled_by_a_stop_and_another_fault_state_is_not_touched():
    fault = Status(
        np.zeros(6), np.zeros(6), state="fault", drives=("off",) * 6, fault="legs [0]: no reply 3× 150 ms (§6)"
    )
    s = _s(Waiting(LEGS, "first", FINISH), lambda: LEGS, fault)
    assert power_step(s) is True and s.sent == ["stop"] and s.started == [FINISH]
    s = _s(Waiting(LEGS, "first", FINISH), lambda: LEGS)  # (off: nothing to settle)
    assert power_step(s) is True and s.sent == []


def test_a_leg_that_still_reads_nothing_after_its_reboot_keeps_waiting_and_says_which():
    st = Status(np.zeros(6), np.array([0, 0, NAN, 0, 0, 0.0]), state="off", drives=("off",) * 6, fault=None)
    s = _s(Waiting(LEGS, "first", FINISH), lambda: [2], st)
    assert power_step(s) is False and s.waiting is not None and "legs [2]" in s.waiting.why and s.started == []


def test_a_look_at_a_g474_that_reports_the_returns_says_so_and_the_powerup_looks_often():
    """#412: a G474 with the drive heartbeat (Status.back not None) reports the drives that come back, so a look is a status read: the waiting
    says it (Waiting.heartbeat) and the Powerup's pace is FAST_PERIOD; a G474 without it is looked at every PERIOD."""
    dark = Status(np.zeros(6), np.full(6, NAN), state="off", drives=("off",) * 6, fault=None, back=())
    s = _s(
        Waiting(LEGS, "first", FINISH), lambda: [], dark
    )  # (the reprobe found no drive reported back: it sent nothing)
    assert not s.waiting.heartbeat and power_step(s) is False and s.waiting.heartbeat and s.sent == []
    old = Status(np.zeros(6), np.full(6, NAN), state="off", drives=("off",) * 6, fault=None)
    s_old = _s(Waiting(LEGS, "first", FINISH), lambda: LEGS, old)
    assert power_step(s_old) is False and not s_old.waiting.heartbeat
    for st, pace in ((s, realpowerup.FAST_PERIOD), (s_old, realpowerup.PERIOD)):
        assert Powerup(cast(Any, SimpleNamespace(snapshot=lambda st=st: (st, None)))).pace() == pace
    assert realpowerup.FAST_PERIOD < realpowerup.PERIOD


def test_a_session_that_is_not_waiting_is_ready_and_nothing_is_done():
    s = _s(None, lambda: pytest.fail("a ready session is not reprobed"))
    assert power_step(s) is True and s.started == []


def test_the_powerup_looks_at_the_session_the_hub_has_now_and_says_a_failed_look_once(caplog):
    waiting = Waiting(LEGS, "first", FINISH)
    s = SimpleNamespace(
        supply=None,
        lamp=None,
        waiting=waiting,
        await_turns=lambda: False,
        power_step=lambda: (_ for _ in ()).throw(RuntimeError("the link went down meanwhile")),
    )
    live = live_stub(snapshot=lambda: (s, None))
    p = Powerup(cast(Any, live), period=0.01)
    assert [p.look() for _ in range(5)] == [False] * 5
    assert caplog.text.count("a look failed") == 1  # (the same reason is said once, not each period)
    s.waiting = None  # the drives came: nothing to look at
    assert p.look() is False
    s.waiting, s.power_step = waiting, lambda: True
    assert p.look() is True


def test_the_powerup_thread_looks_each_period_and_ends_when_stopped():
    seen: list[int] = []
    s = SimpleNamespace(
        supply=None,
        lamp=None,
        waiting=Waiting(LEGS, "x", FINISH),
        turns=realturn.Turns(),
        power_step=lambda: seen.append(1) or False,
    )
    p = Powerup(cast(Any, SimpleNamespace(snapshot=lambda: (s, None), vision=None)), period=0.01)
    p.start()
    try:
        assert holds_within(lambda: len(seen) >= 3)
    finally:
        p.stop()
    assert (
        not p.is_alive() and realpowerup.PERIOD <= 1.0
    )  # (a look about each second at most: an unanswered reboot costs the G474's 0.5 s)


def _waiting_on_view(monkeypatch, motor: str) -> Any:
    """A waiting session whose reads give a dark machine with its supply's switch `motor`."""
    view = View("fault", ("off",) * 6, qok=0, unread=tuple(LEGS), motor=motor)
    monkeypatch.setattr(powerview, "view", lambda *a, **k: view)
    return session_stub(
        waiting=Waiting(LEGS, "x", FINISH), machine=SimpleNamespace(status=lambda: SimpleNamespace(back=None))
    )


def test_with_the_supply_switched_off_a_release_is_done_and_the_other_verbs_name_the_switch(monkeypatch):
    s = _waiting_on_view(monkeypatch, "off")
    assert s.power_rules("release") is True  # (nothing is powered: nothing to send)
    for action in ("enable", "clear", "reboot"):
        with pytest.raises(Refused, match="power motor on") as e:
            s.power_rules(action, leg=0)
        assert e.value.code == "supply_off"


def test_a_release_with_the_link_down_is_answered_by_the_machine_not_by_the_last_switch_or_the_wait(monkeypatch):
    s = _waiting_on_view(monkeypatch, "off")
    view = View("fault", ("off",) * 6, qok=0, unread=tuple(LEGS), motor="off", link="silent 250 ms")
    monkeypatch.setattr(powerview, "view", lambda *a, **k: view)

    def down(action, leg=None):
        raise LinkError(f"power {action}: the link is down")

    s.machine.power = down
    with pytest.raises(LinkError, match="link is down"):
        s.drive_power("release")
    with pytest.raises(Refused) as e:
        s.power_rules("enable")
    assert e.value.code == "link_down"


@pytest.mark.parametrize("tripped", [False, True])
def test_a_release_in_the_dark_sends_nothing_and_one_with_a_tripped_drive_is_sent(monkeypatch, tripped):
    s = _waiting_on_view(monkeypatch, "off")
    if tripped:
        s.waiting = None
        view = View("fault", ("tripped",) + ("off",) * 5, qok=0, motor="off")
        monkeypatch.setattr(powerview, "view", lambda *a, **k: view)
    sent: list[str] = []
    s.send_power = lambda action, leg=None, by=None: sent.append(action)
    s.drive_power("release")
    assert sent == (["release"] if tripped else [])


def test_while_the_drives_give_no_read_only_stop_and_release_are_let_through(monkeypatch):
    s = _waiting_on_view(monkeypatch, "on")
    for action in ("enable", "clear", "reboot"):
        with pytest.raises(Refused, match="no encoder read") as e:
            Session.power_rules(cast(Any, s), action)
        assert e.value.code == "no_motor_power"
    with pytest.raises(Refused) as e:
        Session.require_on(cast(Any, s))
    assert e.value.code == "no_motor_power"
    assert (
        Session.power_rules(cast(Any, s), "release") is False
    )  # (let through: the rules judge it, and nothing refuses it here)
    Session.power_rules(cast(Any, s), "stop")  # (never refused: the rules read nothing for a stop)


def test_a_release_during_the_wait_reaches_the_machine_and_the_wait_stays(monkeypatch):
    s = _waiting_on_view(monkeypatch, "on")
    sent: list[str] = []
    s.send_power = lambda action, leg=None, by=None: sent.append(action)
    s.drive_power("release")
    assert (
        sent == ["release"] and s.waiting is not None
    )  # (a release lifts no wait: the look that follows recovers the legs)


def test_a_release_is_let_through_while_waiting_and_enable_and_driving_are_not():
    from host.served.realreprobe import refuse_while_waiting

    for leg, back in ((None, None), (3, None), (3, (3,)), (4, (3,))):
        refuse_while_waiting(Waiting(LEGS, "x", FINISH), "release", leg=leg, back=back)
    with pytest.raises(Refused) as e:
        refuse_while_waiting(Waiting(LEGS, "x", FINISH), "enable")
    assert e.value.code == "no_motor_power"
    with pytest.raises(Refused):
        refuse_while_waiting(Waiting(LEGS, "x", FINISH), "drive")
    refuse_while_waiting(
        Waiting(LEGS, "x", FINISH), "enable", reads_all=True
    )  # (every leg reads: the turn proof decides, Session.require_on)


def _waiting_on_reads(monkeypatch, unread: tuple[int, ...], state: str, drives: tuple[str, ...], why: str) -> Any:
    """A waiting session whose reads give `unread` legs without a valid read, with the G474 in `state` and the drives `drives`; `why` is what
    the wait holds (the camera's not-yet-confirmed or disagreeing turn)."""
    view = View(state, drives, unread=unread, motor="on")
    monkeypatch.setattr(powerview, "view", lambda *a, **k: view)
    return session_stub(waiting=Waiting(LEGS, why, FINISH), machine=resting_machine(), host=host_stub())


UNCONFIRMED = "the camera has not confirmed leg 2's whole turn"
DISAGREES = "the camera disagrees with leg 2's whole turn"


def test_while_waiting_on_an_unconfirmed_turn_with_every_leg_reading_enable_goes_and_a_move_is_refused(monkeypatch):
    s = _waiting_on_reads(monkeypatch, (), "off", ("off",) * 6, UNCONFIRMED)
    assert Session.power_rules(cast(Any, s), "enable") is False  # (the rules let it go: nothing else refuses it)
    with pytest.raises(Refused, match="no encoder read") as e:
        Session.require_on(cast(Any, s))
    assert e.value.code == "no_motor_power"


def test_while_waiting_on_a_turn_the_camera_disagrees_with_and_every_leg_reading_enable_goes_and_a_move_is_refused(
    monkeypatch,
):
    s = _waiting_on_reads(monkeypatch, (), "off", ("off",) * 6, DISAGREES)
    s.turns.bad[2] = "leg 2: reads 12.0°, +12.00° from the camera's (> 2.50°): not trusted"
    assert Session.power_rules(cast(Any, s), "enable") is False
    with pytest.raises(Refused, match="no encoder read") as e:
        Session.require_on(cast(Any, s))
    assert e.value.code == "no_motor_power"


@pytest.mark.parametrize("unread", [(3,), tuple(LEGS)])
def test_while_waiting_with_a_silent_leg_enable_is_still_refused(monkeypatch, unread):
    s = _waiting_on_reads(monkeypatch, unread, "off", ("off",) * 6, UNCONFIRMED)
    with pytest.raises(Refused, match="no encoder read") as e:
        Session.power_rules(cast(Any, s), "enable")
    assert e.value.code == "no_motor_power"


def test_while_waiting_with_no_status_enable_is_refused_and_never_reaches_the_machine():
    sent: list[str] = []

    def no_status():
        raise LinkError("no STATUS yet")

    s = session_stub(
        waiting=Waiting(LEGS, UNCONFIRMED, FINISH),
        machine=resting_machine(status=no_status, power=lambda action, leg=None: sent.append(action)),
    )
    with pytest.raises(Refused) as e:
        Session.power_rules(cast(Any, s), "enable")
    assert e.value.code == "no_motor_power"
    assert sent == []


@pytest.mark.parametrize("state", ["fault", "off"])
def test_the_wait_look_with_every_leg_reading_releases_and_reboots_nothing(state):
    """realreprobe.reprobe acts only on a silent leg: every leg reading in a fault or off G474 is left as it is."""
    sent: list[str] = []
    st = Status(np.zeros(6), np.zeros(6), state=state, drives=("off",) * 6, fault=None)
    s = session_stub(
        waiting=Waiting(LEGS, UNCONFIRMED, FINISH),
        host=host_stub(enc=Reading(*np.zeros((3, 6)))),
        machine=resting_machine(status=lambda: st, power=lambda action, leg=None: sent.append(action)),
    )
    assert Session.reprobe(cast(Any, s)) == []
    assert sent == []


def test_a_power_step_with_the_machine_on_every_leg_reading_and_the_turn_unconfirmed_stays_waiting_and_sends_nothing():
    sent: list[str] = []
    st = Status(np.zeros(6), np.zeros(6), state="on", drives=("on",) * 6, fault=None)
    s = session_stub(
        waiting=Waiting(LEGS, UNCONFIRMED, FINISH),
        host=host_stub(enc=Reading(*np.zeros((3, 6)))),
        machine=resting_machine(status=lambda: st, power=lambda action, leg=None: sent.append(action)),
    )
    s.turns.unconfirmed[2] = UNCONFIRMED
    assert power_step(cast(Any, s)) is False
    assert sent == []
    assert s.waiting is not None


def test_a_reboot_of_a_leg_whose_drive_answers_is_let_through_while_waiting():
    from host.served.realreprobe import refuse_while_waiting

    refuse_while_waiting(
        Waiting(LEGS, "x", FINISH), "reboot", leg=3, back=(3,)
    )  # its drive is back: the operator's reboot of it is let through
    with pytest.raises(Refused) as e:
        refuse_while_waiting(
            Waiting(LEGS, "x", FINISH), "reboot", leg=4, back=(3,)
        )  # a leg whose drive is not back: still waiting
    assert e.value.code == "no_motor_power"
    with pytest.raises(Refused):
        refuse_while_waiting(
            Waiting(LEGS, "x", FINISH), "reboot", leg=3, back=None
        )  # no heartbeat report: nothing is exempt
    with pytest.raises(Refused):
        refuse_while_waiting(
            Waiting(LEGS, "x", FINISH), "reboot", leg=None, back=(3,)
        )  # a reboot without a leg is never exempt


def _await_up(m: RtMachine) -> None:
    """Wait until the link is up and STATUS is demonstrably flowing again: the premise the unanswered-POWER assertions are judged on, which a
    scheduling hiccup (the daemon's wall-clock silence cut) can have taken away since open()."""
    wait_until(lambda: m.lost is None, 10.0, "the link to come up")
    seen = m.stats["status"] or 0
    wait_until(lambda: (m.stats["status"] or 0) > seen, 10.0, "STATUS to flow again")


@pytest.fixture
def fake():
    g = FakeG474()
    yield g
    g.close()


def test_a_reboot_the_g474_does_not_answer_is_no_link_loss_but_an_unanswered_enable_is(fake):
    """A leg whose drive has no power does not answer a reboot; the link is fine (STATUS flows), and the host asks again each period. Any other
    power command nobody answers still drops the link (the G474 does not hear us)."""
    clock = Clock()
    m = RtMachine(fake.device, IDENTITY, daemon_binary(), clock, EventLog(clock=clock), link_timeout=3.0).open()
    try:
        fake.power_deaf = True
        for n in range(1, 4):
            _await_up(m)
            with pytest.raises(Unanswered):
                m.power("reboot", 2)
            assert m.link.lost is None and m.silent_reboots == n  # (up: the next period asks again)
        said = [e for e in m.log.events() if e["kind"] == "no_reply"]
        assert [e["times"] for e in said] == [
            1,
            2,
        ]  # (the 1st and the 2nd, not every one: the event ring is 5000 events)
        losses = len(m.log.events("lost"))
        _await_up(m)
        with pytest.raises(Unanswered):
            m.power("enable")
        assert holds_within(
            lambda: len(m.log.events("lost")) > losses, 10.0
        )  # (an enable that nobody answered: the link is declared lost, judged on the logged loss, not the transient state a reconnect clears)
    finally:
        m.close()


def test_a_reboot_that_is_answered_clears_the_count(fake):
    clock = Clock()
    m = RtMachine(fake.device, IDENTITY, daemon_binary(), clock, EventLog(clock=clock), link_timeout=3.0).open()
    try:
        fake.qok = QOK_ALL & ~1  # leg 0's crank angle is unknown: the only leg the firmware reboots
        fake.power_deaf = True
        _await_up(m)
        with pytest.raises(Unanswered):
            m.power("reboot", 0)
        fake.power_deaf = False
        _await_up(m)
        m.power("reboot", 0)
        assert m.silent_reboots == 0 and fake.reboots == [0]
    finally:
        m.close()
