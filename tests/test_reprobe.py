"""host/served/realsession.py Session.reprobe: at open, the legs the G474 gave up on (fault, drives off, no read, "no reply") are rebooted
once each, so the hub's session can open after the drives' supply comes back; anything else is left alone. Fakes only, no hardware."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import numpy as np

from host.machine import Status
from host.served.realsession import Session

NAN = float("nan")


def _session(st: Status):
    sent: list = []
    logged: list = []
    machine = SimpleNamespace(status=lambda: st, power=lambda action, leg=None: sent.append((action, leg)))
    clock = SimpleNamespace(now=lambda: 0.0, sleep=lambda s: None)
    s = SimpleNamespace(clock=clock, host=SimpleNamespace(enc=object()), machine=machine,
                        log=SimpleNamespace(add=lambda kind, **kw: logged.append((kind, kw))))
    return cast(Session, s), sent, logged  # (a stand-in with the attributes reprobe reads)


def test_legs_given_up_on_are_rebooted_once_each():
    st = Status(np.zeros(6), np.array([NAN, NAN, 0.1, NAN, 0.2, 0.3]), state="fault", drives=("off",) * 6,
                fault="legs [0]: no reply 3× 150 ms (§6); legs [1]: …")
    s, sent, logged = _session(st)
    assert Session.reprobe(s) == [0, 1, 3]
    assert sent == [("reboot", 0), ("reboot", 1), ("reboot", 3)] and logged[0][0] == "reprobe"


def test_nothing_is_rebooted_unless_the_g474_gave_up_with_every_drive_off():
    q = np.array([NAN] * 6)
    for st in (Status(np.zeros(6), q, state="off", drives=("off",) * 6, fault=None),  # not a fault
               Status(np.zeros(6), q, state="fault", drives=("on",) + ("off",) * 5, fault="legs [0]: no reply"),  # a drive holds torque
               Status(np.zeros(6), q, state="fault", drives=("off",) * 6, fault="leg 2 stalled"),  # another fault
               Status(np.zeros(6), np.zeros(6), state="fault", drives=("off",) * 6, fault="legs [0]: no reply")):  # every leg reads
        s, sent, _ = _session(st)
        assert Session.reprobe(s) == [] and sent == []
