"""#1536, the watchdog's side of a move's end (host/served/realwatch.py `watch`, host/served/realmove.py `settle`): a move holds once the plate
is measured within the tolerance of its end, not at the pass that first sees the plan's time up. The plan ends at rest, but the plate follows it
0.05-0.15 s late (the daemon's pose filter and the link): the verdict taken at that pass read `short` on a plate that arrived 0.1 s later, ~1 move
in 8 on the SIM hub. A plate that never arrives is held SETTLE_S after the move's time, and its verdict says how it stopped."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.base import tracking
from host.served import realmove, realwatch
from host.base.eventlog import EventLog
from tests.livestub import LeaseStub, host_stub, live_stub, resting_machine, runner_stub, session_stub

END = np.array([0.0, 0.0, 37.5, 0.0, 0.0, 0.0])


class _Plan:
    T = 0.078

    def __call__(self, t: float) -> np.ndarray:
        return END


def _watch(measured: np.ndarray, t: float, *, lost: bool = False) -> list:
    """One watchdog pass on a Go that ran its length at host time `t` (t0 0), the plate measured at `measured`: what the watchdog held, in order."""
    go = realmove.Go(_Plan(), t0=0.0)
    host = host_stub(power="on", mode=go, t=t, lost=None, measured=lambda: measured)
    s = session_stub(host=host, runner=runner_stub(), machine=resting_machine(log=EventLog()))
    held: list = []

    def hold(why=None, label="idle", stopped=False, ends=None):
        assert ends is go, "the hold does not say which move it ends: it would end the one that took its place"
        held.append((why, label))

    live = live_stub(
        session=s,
        started_by=7 if lost else None,
        lease=LeaseStub(holder=9 if lost else None),
        current_trial=None,
        _finishing=None,
        _out=lambda m: held.append(("out", m)),
        hold=hold,
    )
    realwatch.watch(live)
    return held


def test_a_move_whose_plate_is_still_on_its_way_is_not_held_at_the_pass_that_sees_its_time_up():
    on_its_way = END - np.array([0.0, 0.0, 3.0, 0.0, 0.0, 0.0])  # 3 mm short: the plate follows late
    assert tracking.residual(on_its_way, END)[0] > tracking.MOVE_TOL_MM
    assert _watch(on_its_way, t=_Plan.T + 0.01) == [], "held before the plate had arrived: the verdict reads `short`"


def test_a_move_is_held_the_pass_the_plate_has_arrived():
    arrived = END + np.array([0.0, 0.0, 0.4 * tracking.MOVE_TOL_MM, 0.0, 0.0, 0.0])
    assert _watch(arrived, t=_Plan.T + 0.01) == [(None, None)]


def test_a_plate_that_never_arrives_is_held_after_the_settle_wait_and_its_verdict_says_short():
    stuck = END - np.array([0.0, 0.0, 5.0, 0.0, 0.0, 0.0])
    assert _watch(stuck, t=_Plan.T + realmove.SETTLE_S - 0.01) == []
    assert _watch(stuck, t=_Plan.T + realmove.SETTLE_S + 0.01) == [(None, None)]
    go: Any = realmove.Go(_Plan(), t0=0.0)
    s = session_stub(
        host=host_stub(power="on", mode=go, t=_Plan.T + realmove.SETTLE_S + 0.01, measured=lambda: stuck, enc=None),
        runner=runner_stub(clock=SimpleNamespace(now=lambda: 3.0)),
    )
    assert realmove.ended(s, go)["outcome"] in ("short", "stale")


def test_a_move_whose_page_left_is_held_with_the_page_told_once_the_plate_has_arrived():
    assert _watch(END, t=_Plan.T + 0.01, lost=True) == [("page #7 no longer leads (the lease is 9)", None)]
    assert _watch(END - np.array([0.0, 0.0, 3.0, 0.0, 0.0, 0.0]), t=_Plan.T + 0.01, lost=True) == []


@pytest.mark.parametrize("delta", [0.0, 0.5, 0.99])
def test_the_move_verdict_and_the_hold_agree_on_the_tolerance(delta):
    """The wait and `ended` read the same rule (tracking.arrived): a plate the wait calls arrived is `done` in the verdict."""
    pose = END + np.array([0.0, 0.0, delta * tracking.MOVE_TOL_MM, 0.0, 0.0, 0.0])
    assert tracking.arrived(*tracking.residual(pose, END))
