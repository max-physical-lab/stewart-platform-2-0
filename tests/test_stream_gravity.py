"""A stream toward a pose where gravity alone takes a drive's room (near a Type-2 singular pose,
docs/impulse-singularity.md §5.4) is refused there: the filter stops short and says why, never a
ValueError in the host tick (it restarted the live session)."""

import numpy as np
import pytest

from host.dynamics import Dynamics
from host.setpoint import StreamFilter
from host.streambudget import GravityLimit, StreamBudget

RATE = 800
HOME = np.array([0, 0, 30, 0, 0, 0], float)
NEAR = np.array([-72.1, 72.3, -10.0, 2.7, 15.4, -16.7])  # σ_min(Ã) 0.005: gravity needs 4.9× a drive's ceiling


@pytest.fixture(scope="module")
def parts(rig_json):
    budget, check = StreamBudget(Dynamics(rig_json), RATE), Dynamics(rig_json)
    return budget, check, Dynamics(rig_json)


def _run(f: StreamFilter, t0: float, seconds: float) -> tuple[np.ndarray, float]:
    x = f.at(t0)
    for j in range(1, int(seconds * RATE)):
        x = f.at(t0 + j / RATE)
    return x, t0 + seconds


def test_the_budget_refuses_there(parts):
    budget, _, _ = parts
    with pytest.raises(GravityLimit):
        budget.at(NEAR)


def test_the_stream_stops_short_and_says_why(parts):
    budget, check, other = parts
    f = StreamFilter(budget, HOME, holds=lambda p: budget.holds(p, check))
    f.set(NEAR)
    x, t = _run(f, 0.0, 3.0)  # raised before (host/streambudget.py at, in the tick)
    why = f.take_refusal()
    assert why is not None and "gravity" in why and f.take_refusal() is None
    assert f.blocked and np.array_equal(f.target, f.good)  # good stands while blocked (the brake can overrun the limit)
    assert not f.moving() and np.abs(x - f.target).max() < 1e-6  # braked back to the last pose its budget held
    assert budget.holds(x, other)
    assert np.linalg.norm(x[:3] - HOME[:3]) > 20  # it went most of the way: the stop is the limit, not the start
    held = f.target.copy()
    f.set(NEAR)  # pushed again: not taken
    assert np.array_equal(f.target, held)
    f.set(HOME)  # back: taken, and it gets there
    assert not f.blocked
    x, _ = _run(f, t, 2.0)
    assert np.abs(x - HOME).max() < 1e-3 and f.take_refusal() is None


def test_the_pages_are_told_once():
    from types import SimpleNamespace

    from host import commands
    out = []
    filt = SimpleNamespace(refused="stopped short: gravity …")
    filt.take_refusal = lambda: (filt.__dict__.pop("refused", None))
    live = SimpleNamespace(safety=SimpleNamespace(poll=lambda: None, drain=lambda: []), mode="idle", entering=None,
                           motion=SimpleNamespace(filter=filt), emit=out.append)
    commands.walked(live)
    commands.walked(live)
    assert out == [{"type": "error", "message": "stream: stopped short: gravity …"}]
