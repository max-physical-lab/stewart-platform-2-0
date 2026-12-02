"""A Stop holds everything, the trim ramp and Vision Follow included (round 5). Pinned here: a frozen trim does not move a held
machine, a trim increment a Stop voided is refused before the zero changes, and Follow's estimate is dropped once Follow is off."""

import json
import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from core import paths
from host.camera import visiontrim
from host.calrun import caltrim
from host.link.wiremsg import Status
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
        self.session = SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), host=SimpleNamespace(cal=None),
                                       calib=SimpleNamespace(rev=None))

    def admitted_epoch(self) -> int:
        return self.epoch

    def check_stop(self, epoch) -> None:
        if epoch is not None and epoch != self.epoch:
            raise ValueError("not run: a Stop came since")


def test_a_trim_whose_stop_came_after_its_admission_changes_no_zero():
    live = _Live(epoch=0)
    epoch = live.admitted_epoch()
    live.epoch += 1  # a Stop lands after the command was admitted
    try:
        caltrim.trim(live, 0, 2.0, check=lambda: live.check_stop(epoch))
    except ValueError:
        pass
    else:
        raise AssertionError("a voided trim was taken")
    assert live.session.host.cal is None, "the zero moved after a Stop"


def test_a_follow_estimate_is_dropped_once_follow_is_off(monkeypatch):
    calls = []
    monkeypatch.setattr(visiontrim.caltrim, "trim", lambda *a, **k: calls.append(a))
    vt = visiontrim.VisionTrim(_Live())
    vt.on = False  # Stop closed Follow
    e = np.tile(np.array([3.0, 0, 0, 0, 0, 0]), (40, 1)) + np.random.default_rng(0).normal(0, 0.01, (40, 6))
    vt._estimate(e)
    assert calls == [], "an estimate ran with Follow off"


def test_a_platform_trim_after_a_stop_hold_does_not_move_the_sent_angles(rig_json, tmp_path, monkeypatch):
    """The probe (scratchpad probe_after_stop_test): a settled Hold, a Stop admitted (the real admission hook), then a trim increment
    taken without a check (a Follow increment that got past the epoch). The held machine's sent angles stay put for 800 ticks."""
    from host.cal import calib
    from host.served import reallive
    from tests.calfixtures import write_cal_file
    from tests.test_host_trim import run

    cal_path = write_cal_file(tmp_path, monkeypatch, {"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1],
                              "turns": [0] * 6, "zero": [0.0] * 6, "current_ma": [1000] * 6, "meta": {"by": "test"}})
    h = Host(rig_json)
    s = SimpleNamespace(host=h, runner=SimpleNamespace(lock=threading.Lock()), calib=calib.load(cal_path), machine=None, log=None)
    live = SimpleNamespace(session=s, vision=None)
    hold = Hold(h.setpoint.copy())
    run(h, 50, hold)  # settled in Hold (what a Stop leaves)
    reallive.RealLive._stop_everything_trim(cast(Any, live))  # the Stop's admission hook: Follow closed, the trim frozen
    assert h.trim_frozen is True
    caltrim.trim(live, 2, 0.5)  # an increment with no check (past the epoch): the zero moves, the held machine must not
    caltrim.flush()
    sent = run(h, 800, hold)
    moved = np.degrees(np.abs(sent[-1] - sent[0]).max())
    assert moved < 1e-6, f"a held machine moved {moved:.3f} deg after a Stop"
