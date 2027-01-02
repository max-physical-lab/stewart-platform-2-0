"""host/served/realsession.py Session.reprobe: at open, control is taken back with no person. The legs with no read while the G474 is in
fault are released if a drive is on, then
rebooted once each; anything else is left alone. Fakes only, no hardware."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from hwc.motor.linkvocab import LinkError, Unanswered
from hwc.motor.linkvocab import Status
from host.link.calmodel import TURN
from host.served import realturn
from host.served.realreprobe import Waiting
from host.served.realsession import Session
from host.served.realturn import Turns
from host.served.relink import cause_of
from host.session.ready import NotReady

NAN = float("nan")
FAULT = "legs [0]: no reply 3× 150 ms; legs [1]: …"


class FakeG474:
    """Status as given; a release turns every drive off. `stuck`: a
    drive that refuses F3 0 (still running) on every release; `refuses`: on that many releases, until a Stop brakes it. A refusal reads
    as the G474 shows it (fw_steps.c released): the drives off as F3 0 goes, then on in a fault FW_SETTLE later."""

    def __init__(self, st: Status, stuck: bool = False, refuses: int = 0):
        self.st, self.stuck, self.refuses, self.sent, self.t = st, stuck, refuses, [], [0.0]
        self.refused_at: float | None = None
        self.fresh_health: tuple[float, SimpleNamespace] | None = None  # a test sets it; None: no leg named ambiguous
        # a test sets it: the last HEALTH, stale (no fresh one)
        self.stale_health: tuple[float, SimpleNamespace] | None = None
        self.heard = True  # a test clears it: no HEALTH has arrived since open (#1346 Boss ruling)
        self.health_stops_on_release = (
            False  # a test sets it: the release silences the HEALTH (the G474 reads none once the drives are off)
        )
        self.released = False  # the release has been sent (a test's camera pose moves with it)
        self.config: list[dict[int, float]] = []  # the CONFIG q_refs the host sent (config_ref)

    def status(self) -> Status:
        if self.refused_at is not None and self.t[0] >= self.refused_at + 0.05:
            self.st, self.refused_at = (
                Status(self.st.t, self.st.q, state="fault", drives=("off",) * 4 + ("on", "off"), fault=STILL),
                None,
            )
        return self.st

    # the last HEALTH, fresh or stale (host/served/realturn.py named_legs); none since open: []
    def health(self) -> list:
        if not self.heard:
            return []
        # otherwise a clear HEALTH has come
        last = self.fresh_health or self.stale_health or (0.0, SimpleNamespace(ambiguous=(None,) * 6))
        return [last]

    def current_health(self) -> tuple[float, SimpleNamespace] | None:  # the fresh HEALTH, if set (realturn.named_legs)
        return self.fresh_health

    def config_ref(self, took: dict[int, float]) -> None:
        self.config.append(dict(took))

    def power(self, action, leg=None):
        self.sent.append((action, leg))
        if action == "release":
            self.st = Status(self.st.t, self.st.q, state="off", drives=("off",) * 6, fault=None)
            self.released = True
            if self.health_stops_on_release:
                self.fresh_health = None
            if self.stuck or self.refuses > 0:
                self.refuses -= 1
                self.refused_at = self.t[0]
        elif action == "stop":
            self.st = Status(self.st.t, self.st.q, state="stopped", drives=self.st.drives, fault=None)


STILL = "release: legs [4] refused F3 0 (still running)"


def _session(g: FakeG474):
    t = g.t

    def sleep(s):
        t[0] += s

    logged: list = []
    s = SimpleNamespace(
        keeper=None,  # the session's pose keeper: none while the session has no reference to keep (basis reads it for a leg with no q_ref sent)
        clock=SimpleNamespace(now=lambda: t[0], sleep=sleep),
        host=SimpleNamespace(enc=object(), finder=SimpleNamespace(camera=SimpleNamespace(fresh=lambda t: None)), t=0.0),
        turns=Turns(),
        machine=g,
        log=SimpleNamespace(add=lambda kind, **kw: logged.append((kind, kw))),
    )
    return cast(Session, s), logged  # (a stand-in with the attributes reprobe reads)


def test_legs_given_up_on_with_the_drives_off_are_rebooted_once_each():
    g = FakeG474(
        Status(np.zeros(6), np.array([NAN, NAN, 0.1, NAN, 0.2, 0.3]), state="fault", drives=("off",) * 6, fault=FAULT)
    )
    s, logged = _session(g)
    assert Session.reprobe(s) == [0, 1, 3]
    assert g.sent == [("reboot", 0), ("reboot", 1), ("reboot", 3)] and logged[0][0] == "reprobe"


def test_drives_that_came_up_on_are_released_once_then_rebooted():
    """12-01: the supply back, the drives up enabled at an unknown angle, the G474 in fault with no read on any leg."""
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="fault", drives=("on",) * 6, fault=FAULT))
    s, _ = _session(g)
    assert Session.reprobe(s) == list(range(6))
    assert g.sent == [("release", None)] + [("reboot", i) for i in range(6)]


def test_a_drive_that_refuses_f3_0_is_stopped_and_released_again_then_every_leg_is_rebooted():
    """12-04: after a motor power cycle leg 4 refused F3 0 (still running) on the release; the drives read off for the first ~0.1 s,
    which the wait took for success, and the reboots that followed were refused. Now: the fault is seen, Stop (F7) brakes it, a second
    release takes, and every silent leg (leg 5 too) is rebooted."""
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="fault", drives=("on",) * 6, fault=FAULT), refuses=1)
    s, logged = _session(g)
    assert Session.reprobe(s) == list(range(6))
    assert g.sent == [("release", None), ("stop", None), ("release", None)] + [("reboot", i) for i in range(6)]
    assert [k for k, _ in logged] == ["reprobe_stop", "reprobe"] and logged[0][1]["fault"] == STILL


def test_a_look_that_reboots_nothing_is_logged_once_not_at_every_look():
    """#657: the wait looks every 0.1 s; a leg the G474 names ambiguous, its retry not due, is rebooted at none of those looks, and each
    used to add the same event, washing the 5,000 of the ring in 9 minutes. Logged again when what is found changes."""
    st = Status(np.zeros(6), np.array([NAN, 0.0, 0.0, 0.0, 0.0, 0.0]), state="fault", drives=("off",) * 6, fault=FAULT)
    g = FakeG474(st)
    # the G474 names leg 0 ambiguous, its HEALTH fresh
    fresh = (0.0, SimpleNamespace(ambiguous=(0.2, None, None, None, None, None)))
    g.health = lambda: [fresh]
    g.fresh_health = fresh  # named_legs reads the current HEALTH (host/served/realturn.py)
    s, logged = _session(g)
    s.turns.attempts[0] = 0.0  # (asked just now: not due again)
    for _ in range(50):
        assert Session.reprobe(s) == []
    assert [kind for kind, _ in logged] == ["reprobe"]
    g.st = Status(st.t, st.q, state="fault", drives=st.drives, fault="another cause")
    Session.reprobe(s)
    Session.reprobe(s)
    assert [kind for kind, _ in logged] == ["reprobe", "reprobe"] and logged[1][1]["fault"] == "another cause"


def test_drives_that_do_not_go_off_end_the_open_with_why():
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="fault", drives=("on",) * 6, fault=FAULT), stuck=True)
    s, _ = _session(g)
    with pytest.raises(LinkError, match="did not go off.*refused F3 0"):
        Session.reprobe(s)
    assert not any(a == "reboot" for a, _ in g.sent) and g.sent.count(("stop", None)) == 1


def test_a_leg_left_unread_while_off_is_rebooted():
    """12-04: the drives released (a release taken, or an earlier host's), the machine off with leg 4 still unread (adopted, qok 0): the
    G474 reboots a leg in off as in fault, and the session would wait for that read forever."""
    g = FakeG474(
        Status(np.zeros(6), np.array([0.0, 0.1, 0.2, 0.3, NAN, 0.4]), state="off", drives=("off",) * 6, fault=None)
    )
    s, _ = _session(g)
    assert Session.reprobe(s) == [4] and g.sent == [("reboot", 4)]


def test_nothing_is_done_unless_the_g474_is_off_or_in_fault_with_a_leg_unread():
    for st in (
        Status(np.zeros(6), np.full(6, NAN), state="on", drives=("on",) * 6, fault=None),  # neither off nor a fault
        Status(np.zeros(6), np.zeros(6), state="fault", drives=("off",) * 6, fault=FAULT),  # every leg reads
    ):
        g = FakeG474(st)
        s, _ = _session(g)
        assert Session.reprobe(s) == [] and g.sent == []


def test_a_reboot_the_g474_does_not_answer_is_the_legs_unread_not_a_dead_link():
    """12-05, REAL with the motor power off: the G474 sends status (every leg NaN) but gives no reply to `power reboot` (it waits on a
    silent drive). That is the legs' state (host/safety/boardstate.py no_motor_power), not the board's silence (no_answer)."""
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="fault", drives=("off",) * 6, fault=FAULT))

    def power(action, leg=None):
        g.sent.append((action, leg))
        raise Unanswered("power reboot: no reply to command 3")

    g.power = power
    s, _ = _session(g)
    with pytest.raises(NotReady) as e:
        Session.reprobe(s)
    assert e.value.legs == list(range(6)) and "no reply to command 3" in str(e.value)
    assert (
        cause_of(e.value) == "no_answer"
    )  # (opened_session keeps such a session connected and waiting: tests/test_realpowerup.py)


def test_a_reboot_failed_otherwise_stays_a_link_error():
    """Any other LinkError during the reboot (the link gone under it: realmachine raises Unanswered only while STATUS flowed): the
    board's silence, cause no_answer, not the legs'."""
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="fault", drives=("off",) * 6, fault=FAULT))

    def power(action, leg=None):
        raise LinkError("no reply to command 3 (/dev/cu.usbmodem101: hung up)")

    g.power = power
    s, _ = _session(g)
    with pytest.raises(LinkError) as e:
        Session.reprobe(s)
    assert not isinstance(e.value, NotReady) and cause_of(e.value) == "no_answer"


def test_a_stop_the_g474_refuses_while_off_is_nothing_to_brake_not_a_failure():
    """12-06, REAL log: the machine was off while a drive still read on (a release the drive had not yet answered); the reprobe's Stop was refused
    with "stop: not while off", which ended the open as an unnamed failure. Off has nothing to release or to brake: both are asked again, and the
    drives that do not go off are the named LinkError."""
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="off", drives=("on",) + ("off",) * 5, fault=None))

    def power(action, leg=None):
        g.sent.append((action, leg))
        raise ValueError(f"{action}: not while off")

    g.power = power
    s, logged = _session(g)
    with pytest.raises(LinkError, match="did not go off") as e:
        Session.reprobe(s)
    assert (
        not isinstance(e.value, ValueError) and ("stop", None) in g.sent and not any(a == "reboot" for a, _ in g.sent)
    )
    assert [k for k, _ in logged] == ["reprobe_stop"]


def _heartbeat(back, q=(NAN, NAN, 0.1, NAN, 0.2, 0.3), state="fault", drives=("off",) * 6) -> Status:
    return Status(
        np.zeros(6), np.array(q), state=state, drives=drives, fault=FAULT if state == "fault" else None, back=back
    )


def test_a_g474_with_the_drive_heartbeat_has_only_the_legs_it_reports_back_rebooted():
    """#412: the G474 pings the silent legs and reports the drives that answered (Status.back); the host recovers those and probes nothing."""
    g = FakeG474(_heartbeat(back=(1, 3)))
    s, logged = _session(g)
    assert Session.reprobe(s) == [1, 3] and g.sent == [("reboot", 1), ("reboot", 3)] and logged[0][1]["legs"] == [1, 3]


def test_a_g474_with_the_heartbeat_that_reports_no_drive_back_is_sent_nothing():
    """The motor power is off: every leg silent, none reported. The old host rebooted all six each look (each an unanswered 0.5 s command)."""
    g = FakeG474(_heartbeat(back=(), q=[NAN] * 6))
    s, logged = _session(g)
    assert (
        Session.reprobe(s) == [] and g.sent == [] and logged == [] and g.t[0] == 0.0
    )  # (a look does not wait: the next look finds the report)


def test_an_open_waits_for_the_first_report_of_a_g474_whose_heartbeat_has_not_come_round_yet():
    """A freshly booted G474's first ping is up to a period away: an open (ping_wait) waits for it and takes the drives reported while it waits."""

    class Late(FakeG474):
        def status(self) -> Status:
            return _heartbeat(back=(0, 1, 3) if self.t[0] >= 0.3 else ())

    g = Late(_heartbeat(back=()))
    s, _ = _session(g)
    assert Session.reprobe(s, ping_wait=1.0) == [0, 1, 3] and g.sent == [("reboot", 0), ("reboot", 1), ("reboot", 3)]
    assert 0.3 <= g.t[0] < 0.4  # (as soon as the report came: no more waiting than that)
    g = FakeG474(_heartbeat(back=()))  # (nothing ever reported: the wait ends at ping_wait and nothing is sent)
    s, _ = _session(g)
    assert Session.reprobe(s, ping_wait=0.5) == [] and g.sent == [] and 0.5 <= g.t[0] < 0.6


def test_a_g474_with_the_heartbeat_whose_drives_came_up_enabled_is_released_once_first():
    g = FakeG474(_heartbeat(back=(0, 1, 3), drives=("on",) * 6))
    s, _ = _session(g)
    assert Session.reprobe(s) == [0, 1, 3] and g.sent == [
        ("release", None),
        ("reboot", 0),
        ("reboot", 1),
        ("reboot", 3),
    ]


def test_a_g474_without_the_heartbeat_is_probed_the_old_way_even_after_an_open_waited_for_it():
    g = FakeG474(_heartbeat(back=None))
    s, _ = _session(g)
    assert (
        Session.reprobe(s, ping_wait=1.0) == [0, 1, 3]
        and g.sent == [("reboot", 0), ("reboot", 1), ("reboot", 3)]
        and g.t[0] == 0.0
    )  # (no wait for a report it cannot make)


def test_another_legs_drive_on_does_not_hold_back_the_reboot_of_a_silent_leg_whose_own_drive_is_off():
    """Bench 12-11, the supply switched on: leg 4 came back first and its drive came up enabled; the G474 refuses a release while a leg's boot failed (fw_power.c),
    so waiting for every drive off before rebooting legs 0, 1, 3 as they reported back was a loop of refused releases for ever. The reboot needs only its own leg disabled."""
    g = FakeG474(_heartbeat(back=(0, 1, 3), drives=("off", "off", "off", "off", "on", "off")))
    s, _ = _session(g)
    assert Session.reprobe(s) == [0, 1, 3] and g.sent == [("reboot", 0), ("reboot", 1), ("reboot", 3)]


def test_a_leg_named_before_the_release_whose_health_stops_with_it_is_neither_sent_nor_rebooted(monkeypatch):
    """#1419: leg 1 was named ambiguous by the HEALTH read before the drives went off, and its pick was accepted then. The release silences that HEALTH:
    the pick is not sent (the G474 holds a turn the host can no longer stand behind), and leg 1 is not rebooted; legs 0 and 3 are, as before."""
    g = FakeG474(
        Status(
            np.zeros(6),
            np.array([NAN, NAN, 0.1, NAN, 0.2, 0.3]),
            state="fault",
            drives=("on",) + ("off",) * 5,
            fault=FAULT,
        )
    )
    delta = math.radians(1.5)
    g.fresh_health = (0.0, SimpleNamespace(ambiguous=(None, delta, None, None, None, None)))
    g.health_stops_on_release = True
    s, _ = _session(g)
    s.turns.applied[1] = 0.8  # the q_ref the G474 holds for leg 1 (the basis of its pick)
    monkeypatch.setattr(realturn, "camera_crank", lambda _s: np.array([NAN, 0.8 + delta, NAN, NAN, NAN, NAN]))
    assert Session.reprobe(s) == [0, 3]
    assert g.config == [] and g.sent == [("release", None), ("reboot", 0), ("reboot", 3)]


def test_a_leg_its_stale_health_names_is_neither_sent_nor_rebooted_and_the_wait_says_why(monkeypatch):
    """#1346 (FwSafety): the G474's ambiguity persists, so its last HEALTH holds leg 1 at any age; its Δ comes from a fresh HEALTH only. With that
    HEALTH stale, leg 1's pick is refused (not guessed): nothing is sent for it, it is not rebooted, the legs it does not name are, and the waiting
    view says why."""
    g = FakeG474(
        Status(
            np.zeros(6),
            np.array([NAN, NAN, 0.1, NAN, 0.2, 0.3]),
            state="fault",
            drives=("off",) * 6,
            fault=FAULT,
        )
    )
    delta = math.radians(1.5)
    g.stale_health = (0.0, SimpleNamespace(ambiguous=(None, delta, None, None, None, None)))
    s, _ = _session(g)
    s.turns.applied[1] = 0.8  # the q_ref the G474 holds for leg 1 (the basis of its pick)
    monkeypatch.setattr(realturn, "camera_crank", lambda _s: np.array([NAN, 0.8 + delta, NAN, NAN, NAN, NAN]))
    assert Session.reprobe(s) == [0, 3]
    assert g.config == [] and g.sent == [("reboot", 0), ("reboot", 3)]
    s.waiting = Waiting(
        [0, 1, 3], "the G474 names legs [1] ambiguous: their drives came back over a moved shaft", None, False
    )
    view = realturn.waiting_view(s)
    assert view is not None and "not guessed" in view["turns"]["1"], view


def test_no_health_since_open_holds_every_silent_leg_and_says_why():
    """#1346 (Boss ruling): no HEALTH has arrived since open, so the G474's ambiguity is unknown, and unknown is never clear: the act-time gate holds
    every silent leg (nothing sent, nothing rebooted), and each leg says why."""
    g = FakeG474(
        Status(
            np.zeros(6),
            np.array([NAN, NAN, 0.1, NAN, 0.2, 0.3]),
            state="fault",
            drives=("off",) * 6,
            fault=FAULT,
        )
    )
    g.heard = False
    s, _ = _session(g)
    assert Session.reprobe(s) == []
    assert g.sent == [] and g.config == []
    assert all("since open" in s.turns.refused.get(leg, "") for leg in (0, 1, 3)), s.turns.refused


def test_the_q_ref_sent_after_a_release_is_the_whole_turn_of_the_camera_read_after_it(monkeypatch):
    """#1419: the camera pose is read again once the drives are off, and the CONFIG names that read: a camera that moved a whole turn with the release
    gives the q_ref the G474 is sent (the camera's turn, with the encoder's fraction), not the one read before it. The HEALTH stays fresh throughout,
    so leg 1 is named and sent, then rebooted."""
    g = FakeG474(
        Status(
            np.zeros(6),
            np.array([NAN, NAN, 0.1, NAN, 0.2, 0.3]),
            state="fault",
            drives=("on",) + ("off",) * 5,
            fault=FAULT,
        )
    )
    delta = math.radians(1.5)
    g.fresh_health = (0.0, SimpleNamespace(ambiguous=(None, delta, None, None, None, None)))
    s, _ = _session(g)
    s.turns.applied[1] = 0.8
    moved = TURN  # rad: the camera moved a whole turn with the release, so the camera read after it sets the turn named
    monkeypatch.setattr(
        realturn,
        "camera_crank",
        lambda _s: np.array([NAN, 0.8 + delta + (moved if g.released else 0.0), NAN, NAN, NAN, NAN]),
    )
    assert Session.reprobe(s) == [0, 1, 3]
    assert g.config == [{1: pytest.approx(0.8 + delta + moved)}]
    assert g.sent == [("release", None), ("reboot", 0), ("reboot", 1), ("reboot", 3)]
