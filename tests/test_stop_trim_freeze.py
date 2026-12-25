"""A Stop holds everything, the trim ramp included (round 5): a frozen trim does not move a held machine, and only the daemon freezes it."""

import pytest
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from tests import built
from tests.trim_freeze_support import drive_host, make_live, run

from host.base.linkvocab import Status
from host.session.host import Hold, Host
from kin.crank import ZERO
from host.served.realmodes import Plan, Request


def _status(t: float, q: np.ndarray) -> Status:
    return Status(t=np.full(6, t), q=q, state="on", drives=("on",) * 6, fault=None, now=t)


def test_a_frozen_trim_does_not_move_a_held_machine_while_its_zero_is_off():
    host = Host(built.fresh_rig(), 800)
    q_hold = host.ik.solve(ZERO, np.zeros(host.ik.n))
    host.cal = np.array([0.05, 0, 0, 0, 0, 0], float)  # a zero error the trim ramps toward (not yet taken)
    host.trim = np.zeros(6)
    host.trim_frozen = True
    t = 0.0
    for _ in range(200):  # on and held (Hold): the ramp would move the trim toward the zero, frozen it does not
        t += 1 / 800
        host.tick(t, _status(t, q_hold))
    assert np.array_equal(host.trim, np.zeros(6)), "a frozen trim moved a held machine"
    host.trim_frozen = False  # the control: thawed, the same ramp moves
    for _ in range(200):
        t += 1 / 800
        host.tick(t, _status(t, q_hold))
    assert np.abs(host.trim).max() > 0, "the control did not move: the test proves nothing"


def test_a_stop_during_a_drive_holds_the_trim_through_the_drive_window_and_the_hold_after_it(rig_json):
    """Round 6 block 1: the Stop's freeze is set at admission, before the G474 reply; the drive still ticks until Hold, and the trim must
    not move during those ticks (the old release on the first non-Hold tick moved it 2.79 deg). Then Hold for 800 ticks: no motion."""
    from host.session.host import Hold

    h, drive = drive_host(rig_json, 0.05)
    h.trim_frozen = True  # the daemon's freeze, mirrored in
    sent = run(h, 20, drive)  # still driving until the reply
    assert h.trim is not None and np.array_equal(h.trim, np.zeros(6)), "the trim moved in the drive window after a Stop"
    sent += run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[0]).max() < 1e-9, "the held machine moved after a Stop"


def test_rezero_settle_brakes_an_on_machine_and_refuses_one_that_stays_on():
    """Round 6: rezero's settle_for_zero is a power action (the brake a Stop also sends), not a drive. It runs before a zero is taken and
    only leaves the machine off or stopped; a machine that stays on is refused before any zero is written. The Stop's trim freeze is not its
    work: a zero taken on an off or stopped machine does not need it."""

    from host.calrun import rezero

    states = ["on", "stopped"]
    calls: list = []

    def status():
        return SimpleNamespace(state=states[0])

    def power(a):
        calls.append(a)
        states.pop(0)

    m = SimpleNamespace(status=status, power=power)
    session = SimpleNamespace(machine=m, clock=SimpleNamespace(sleep=lambda s: None))
    rezero.settle_for_zero(session)
    assert calls == ["stop"]

    stuck = SimpleNamespace(status=lambda: SimpleNamespace(state="on"), power=lambda a: None)
    with pytest.raises(ValueError, match="not while on"):
        rezero.settle_for_zero(SimpleNamespace(machine=stuck, clock=SimpleNamespace(sleep=lambda s: None)))


def test_a_start_trial_that_fails_before_its_install_leaves_the_trim_frozen(rig_json):
    """A start that fails before its install changes no freeze: Python never writes the freeze (the daemon's, mirrored in), so a
    failure leaves the mirrored value as it was."""
    from host.served import reallive

    h, _ = drive_host(rig_json, 0.05)
    h.trim_frozen = True
    live = make_live(h)
    p = Plan(Request("balance", 1.0, 1.0, None, "home"), "S1", 1.0)
    with pytest.raises(RuntimeError):
        reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
    assert h.trim_frozen is True, "a start that failed before its install thawed the trim"
    reallive.RealLive.hold(cast(Any, live))
    sent = run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[0]).max() < 1e-9, "the held machine moved after a failed start"
