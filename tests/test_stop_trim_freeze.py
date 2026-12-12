"""A Stop holds everything, the trim ramp and Vision Follow included (round 5). Pinned here: a frozen trim does not move a held
machine, a trim increment a Stop voided is refused before the zero changes, and Follow's estimate is dropped once Follow is off."""

import json
import pytest
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.served.stopadmission import TrimFreeze
from tests.livestub import session_stub, snapshot_of, stops_for
from tests.trim_freeze_support import drive_host, make_live, run

from core import paths
from host.camera import visiontrim
from host.calrun import caltrim
from host.link.wiremsg import Status
from host.rules.level import RAMP, RAMP_ACC
from host.session.host import Hold, Host
from kin.crank import ZERO

RIG = json.loads(paths.rig_json().read_text())


def _status(t: float, q: np.ndarray) -> Status:
    return Status(t=np.full(6, t), q=q, state="on", drives=("on",) * 6, fault=None, now=t)


def test_a_frozen_trim_does_not_move_a_held_machine_while_its_zero_is_off():
    host = Host(RIG, 800)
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
    live = SimpleNamespace(session=session_stub(host=SimpleNamespace(cal=None, trim_frozen=False), calib=SimpleNamespace(rev=None)), vision=None)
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
    live = SimpleNamespace(session=s, vision=None)
    live.stops = stops_for(live)
    hold = Hold(h.setpoint.copy())
    run(h, 50, hold)  # settled in Hold (what a Stop leaves)
    TrimFreeze(live).close_and_freeze()  # the Stop's admission hook: Follow closed, the trim frozen
    assert h.trim_frozen is True
    with pytest.raises(ValueError, match="froze the trim"):
        caltrim.trim(live, 2, 0.5)  # refused while frozen, with or without an epoch (round 9 decision 4: the freeze is checked on every trim)
    caltrim.flush()
    sent = run(h, 800, hold)
    moved = np.degrees(np.abs(sent[-1] - sent[0]).max())
    assert moved < 1e-6, f"a held machine moved {moved:.3f} deg after a Stop"


def test_a_stop_during_a_drive_holds_the_trim_through_the_drive_window_and_the_hold_after_it(rig_json):
    """Round 6 block 1: the Stop's freeze is set at admission, before the G474 reply; the drive still ticks until Hold, and the trim must
    not move during those ticks (the old release on the first non-Hold tick moved it 2.79 deg). Then Hold for 800 ticks: no motion."""
    from host.session.host import Hold

    h, drive = drive_host(rig_json, 0.05)
    h.trim_frozen = True  # the Stop's admission (TrimFreeze.close_and_freeze)
    sent = run(h, 20, drive)  # still driving until the reply
    assert h.trim is not None and np.array_equal(h.trim, np.zeros(6)), "the trim moved in the drive window after a Stop"
    sent += run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[0]).max() < 1e-9, "the held machine moved after a Stop"


def test_a_new_drive_installed_after_a_stop_moves_the_trim_again(rig_json):
    """The freeze is cleared by the install of a new drive (reallive.drive, under the runner's lock), not by the mode alone."""
    from types import SimpleNamespace

    from host.served import reallive

    h, drive = drive_host(rig_json, 0.05)
    h.trim_frozen = True
    run(h, 20, drive)
    assert h.trim is not None and np.array_equal(h.trim, np.zeros(6))
    stub = SimpleNamespace(session=session_stub(host=h), spec=SimpleNamespace(kind="emu"), check_stop=lambda e: None, started_by=None, recording=None)
    stub.stops = stops_for(stub)
    stub.snapshot = snapshot_of(stub)
    reallive.RealLive.drive(cast(Any, stub), "page", drive, None)  # the install: the freeze is released under the lock
    run(h, 200, drive)
    assert h.trim is not None and np.abs(h.trim).max() > 0, "a new drive did not move the trim: the freeze outlived its Stop"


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


def test_a_new_drive_after_a_stop_then_the_stops_trailing_hold_leaves_the_trim_frozen(rig_json):
    """Round 7 P1 (the review's probe): a Stop freezes the trim; a new drive is installed after it (a thaw); the Stop's trailing hold lands
    after that drive. The hold owns the freeze: the held machine does not move for 800 ticks."""
    from host.served import reallive

    h, drive = drive_host(rig_json, 0.05)
    h.trim_frozen = True  # the Stop's admission
    live = make_live(h)
    run(h, 5, drive)
    live.drive("page", drive, None)  # a new drive admitted after the Stop: its install thaws the trim
    run(h, 5, drive)
    reallive.RealLive.hold(cast(Any, live), stopped=True)  # the Stop's trailing hold (round 9 decision 4: the flag is what freezes)
    assert h.trim_frozen is True, "the Stop's trailing hold did not re-assert the freeze"
    sent = run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[100]).max() < 1e-9, "the held machine moved after a Stop's hold"  # (after the trim's settle: 50 ms, #347)
    assert np.abs(sent[-1] - sent[0]).max() <= RAMP**2 / (2 * RAMP_ACC) + 1e-9, "the frozen trim moved past its settle"


def test_a_start_trial_that_fails_before_its_install_leaves_the_trim_frozen(rig_json):
    """Round 7 P2 (the review's probe): start_trial thawed the trim before its fallible steps (the ready gate); a raise after the thaw
    left the machine held with the trim free (2.79 deg in 800 Held ticks). The thaw is the last step, and a failure re-freezes."""
    from host.served import reallive

    h, _ = drive_host(rig_json, 0.05)
    h.trim_frozen = True
    live = make_live(h)
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", secs=1.0, record=None, at=None), stage="S1", tier="t", scale=1.0)
    with pytest.raises(RuntimeError):
        reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
    assert h.trim_frozen is True, "a start that failed before its install thawed the trim"
    reallive.RealLive.hold(cast(Any, live))
    sent = run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[0]).max() < 1e-9, "the held machine moved after a failed start"


def test_a_trial_that_starts_thaws_the_trim_as_its_last_step(rig_json):
    """Round 7 P2, the success path: the trial's Balance is installed, the trim follows it again (the last step of start_trial)."""
    from host.served import reallive

    h, _ = drive_host(rig_json, 0.05)
    h.trim_frozen = True
    plant = SimpleNamespace(home=np.zeros(6), m=SimpleNamespace(geom=lambda name: SimpleNamespace(size=[0.1, 0.1, 0.01])))
    live = make_live(h, ready=lambda: (plant,))
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", secs=1.0, record=None, at=None), stage="S1", tier="t", scale=1.0)
    reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
    assert live.trial is not None, "the trial did not start"
    assert h.trim_frozen is False, "a started trial did not thaw the trim"
