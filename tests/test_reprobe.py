"""host/served/realsession.py Session.reprobe: at open, control is taken back with no person. The legs with no read while the G474 is in
fault are released (twice: the G474 confirms a release over unknown legs) if a drive is on, then rebooted once each; anything else is left
alone. Fakes only, no hardware."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from host.link.linkio import LinkError
from host.link.wiremsg import Status
from host.served.realsession import Session

NAN = float("nan")
FAULT = "legs [0]: no reply 3× 150 ms; legs [1]: …"


class FakeG474:
    """Status as given; a release is refused once (the G474's confirmation), then turns every drive off unless `stuck`."""

    def __init__(self, st: Status, stuck: bool = False):
        self.st, self.stuck, self.sent, self.asked = st, stuck, [], 0

    def status(self) -> Status:
        return self.st

    def power(self, action, leg=None):
        if action == "release":
            self.asked += 1
            if self.asked == 1:
                raise ValueError("release over unknown legs: ask again within 10 s to confirm")
            if not self.stuck:
                self.st = Status(self.st.t, self.st.q, state="off", drives=("off",) * 6, fault=None)
        self.sent.append((action, leg))


def _session(g: FakeG474):
    t = [0.0]

    def sleep(s):
        t[0] += s
    logged: list = []
    s = SimpleNamespace(clock=SimpleNamespace(now=lambda: t[0], sleep=sleep), host=SimpleNamespace(enc=object()), machine=g,
                        log=SimpleNamespace(add=lambda kind, **kw: logged.append((kind, kw))))
    return cast(Session, s), logged  # (a stand-in with the attributes reprobe reads)


def test_legs_given_up_on_with_the_drives_off_are_rebooted_once_each():
    g = FakeG474(Status(np.zeros(6), np.array([NAN, NAN, 0.1, NAN, 0.2, 0.3]), state="fault", drives=("off",) * 6, fault=FAULT))
    s, logged = _session(g)
    assert Session.reprobe(s) == [0, 1, 3]
    assert g.sent == [("reboot", 0), ("reboot", 1), ("reboot", 3)] and logged[0][0] == "reprobe"


def test_drives_that_came_up_on_are_released_with_the_confirmation_then_rebooted():
    """12-01: the supply back, the drives up enabled at an unknown angle, the G474 in fault with no read on any leg."""
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="fault", drives=("on",) * 6, fault=FAULT))
    s, _ = _session(g)
    assert Session.reprobe(s) == list(range(6))
    assert g.sent == [("release", None)] + [("reboot", i) for i in range(6)] and g.asked == 2


def test_drives_that_do_not_go_off_end_the_open_with_why():
    g = FakeG474(Status(np.zeros(6), np.full(6, NAN), state="fault", drives=("on",) * 6, fault=FAULT), stuck=True)
    s, _ = _session(g)
    with pytest.raises(LinkError, match="did not go off"):
        Session.reprobe(s)
    assert not any(a == "reboot" for a, _ in g.sent)


def test_nothing_is_done_unless_the_g474_is_in_fault_with_a_leg_unread():
    for st in (Status(np.zeros(6), np.full(6, NAN), state="off", drives=("off",) * 6, fault=None),  # not a fault
               Status(np.zeros(6), np.zeros(6), state="fault", drives=("off",) * 6, fault=FAULT)):  # every leg reads
        g = FakeG474(st)
        s, _ = _session(g)
        assert Session.reprobe(s) == [] and g.sent == []
