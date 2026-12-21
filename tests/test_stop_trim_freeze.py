"""A Stop holds everything, the trim ramp and Vision Follow included (round 5). Pinned here: a frozen trim does not move a held
machine, a trim increment a Stop voided is refused before the zero changes, and Follow's estimate is dropped once Follow is off."""

import pytest
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.served.stopadmission import TrimFreeze
from tests import built
from tests.livestub import live_stub, session_stub, stops_for
from tests.trim_freeze_support import drive_host, make_live, run

from host.camera import visiontrim
from host.calrun import caltrim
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


class _Live:
    def __init__(self, epoch: int = 0):
        self.epoch = epoch
        self.session = session_stub(host=SimpleNamespace(cal=None), calib=SimpleNamespace(rev=None))

    def admitted_epoch(self) -> int:
        return self.epoch

    def check_stop(self, epoch) -> None:
        if epoch is not None and epoch != self.epoch:
            raise ValueError("not run: a Stop came since")


def test_a_trim_whose_stop_came_after_its_admission_changes_no_zero():
    live = live_stub(
        session=session_stub(host=SimpleNamespace(cal=None, trim_frozen=False), calib=SimpleNamespace(rev=None)),
        vision=None,
    )
    live.stops = stops_for(live)
    epoch = live.stops.admitted_epoch(None)  # the command's admission
    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # a Stop lands after it
    live.stops.give_token()
    with pytest.raises(ValueError, match="Stop came"):
        caltrim.trim(live, 0, 2.0, epoch=epoch)
    assert live.session.host.cal is None, "the zero moved after a Stop"


def test_a_follow_estimate_is_dropped_once_follow_is_off(monkeypatch):
    calls = []
    monkeypatch.setattr(visiontrim.caltrim, "trim", lambda *a, **k: calls.append(a))
    vt = visiontrim.VisionTrim(_Live(), clock=lambda: 0.0)
    vt.set_on(True)
    row = {"t_exp": 1e9, "ok": True, "trusted": True, "e_deg": [3.0, 0, 0, 0, 0, 0]}
    for _ in range(visiontrim.N - 1):
        vt.consume(row)
    vt.set_on(False)  # Stop closed Follow before the batch's last row: no estimate runs
    vt.consume(row)
    assert calls == [], "an estimate ran with Follow off"


def test_a_platform_trim_after_a_stop_hold_does_not_move_the_sent_angles(rig_json, tmp_path, monkeypatch):
    """The probe (scratchpad probe_after_stop_test): a settled Hold, a Stop admitted (the real admission hook), then a trim increment
    taken without a check (a Follow increment that got past the epoch). The held machine's sent angles stay put for 800 ticks."""
    from host.cal import calib
    from tests.calfixtures import write_cal_file
    from tests.test_host_trim import run

    cal_path = write_cal_file(
        tmp_path,
        monkeypatch,
        {
            "version": 1,
            "legmap": [1, 2, 3, 4, 5, 6],
            "sign": [1, -1, 1, -1, 1, -1],
            "turns": [0] * 6,
            "zero": [0.0] * 6,
            "current_ma": [1000] * 6,
            "meta": {"by": "test"},
        },
    )
    h = Host(rig_json)
    s = session_stub(host=h, calib=calib.load(cal_path), machine=None, log=None)
    live = live_stub(session=s, vision=None)
    live.stops = stops_for(live)
    hold = Hold(h.setpoint.copy())
    run(h, 50, hold)  # settled in Hold (what a Stop leaves)
    TrimFreeze(
        live
    ).close_follow()  # the Stop's admission hook: Follow closed (the freeze is the daemon's, mirrored in)
    assert h.trim_frozen is False, "the Stop's admission wrote the freeze itself"
    h.trim_frozen = True  # the daemon's freeze, mirrored into the host from its telemetry
    with pytest.raises(ValueError, match="froze the trim"):
        caltrim.trim(
            live, 2, 0.5
        )  # refused while frozen, with or without an epoch (round 9 decision 4: the freeze is checked on every trim)
    caltrim.flush()
    sent = run(h, 800, hold)
    moved = np.degrees(np.abs(sent[-1] - sent[0]).max())
    assert moved < 1e-6, f"a held machine moved {moved:.3f} deg after a Stop"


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
    only leaves the machine off or stopped; a machine that stays on is refused before any zero is written. Its Stop-side effects (Follow
    closed, trim frozen) are the Stop admission's, which a zero taken on an off or stopped machine does not need: documented, pinned here."""
    from types import SimpleNamespace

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


def test_the_stops_admission_closes_follow_but_never_writes_the_freeze(rig_json):
    """#1678: the freeze has one owner, the daemon. Admission closes Follow only; the gate reads the mirrored cell, and nothing in
    Python writes it (the runner's mirror of the telemetry bit is the served writer)."""
    h, _ = drive_host(rig_json, 0.05)
    live = make_live(h)
    calls: list = []
    live.vision = SimpleNamespace(set_follow=lambda on, who=None, client=None: calls.append(on))
    trim = TrimFreeze(live)
    trim.close_follow()
    assert calls == [False], "the Stop's admission did not close Follow"
    assert h.trim_frozen is False and trim.frozen() is False, "the admission wrote the freeze"
    h.trim_frozen = True  # the daemon's freeze, mirrored in
    assert trim.frozen() is True, "the gate does not read the mirrored freeze"
