"""The crank-level rig's stream: the legs follow a streamed target theta through the one stream filter (host/rules/setpoint.py) on the rig's
budget (host/rules/streamparts.py CrankBudget: the speed ceiling is MOVE_PEAK_MAX, the room is accel.A_LIM): no leg's commanded speed is above
the ceiling, no acceleration above the cap, and a re-target replaces the last one. A move or a run takes the legs: a stream is refused then."""

import numpy as np
import pytest

from host.safety import accel
from host.cranklevel import rigverbs as crank
from host.base.refused import Refused
from host.base.rigdata import MOVE_PEAK_MAX
from host.rules.rigmap import to_crank
from tests.test_crankrig_engine import Machine, engine, tick


def _commanded(eng, n: int, dt: float):
    """The commanded angles (deg) of `n` ticks at `dt`, as the engine sends them."""
    out = []
    for _ in range(n):
        eng.clock.t += dt
        t = eng.clock.now()
        eng.m.send(eng.tick(t, eng.m.status()), t)
        out.append(np.degrees(eng.m.sent[-1]).copy())
    return np.array(out)


def test_a_stream_reaches_its_target_within_the_follow_limits():
    m = Machine(state="on", follow=True)
    eng = engine(m)
    tick(eng, 2, dt=1 / 800)
    crank.stream(eng, {"target": 30.0}, 0)  # every leg to theta 30
    dt = 1 / 800
    sent = _commanded(eng, 6000, dt)  # 7.5 s
    vel = np.diff(sent, axis=0) / dt
    acc = np.diff(vel, axis=0) / dt
    print(
        "\nSTREAM max speed", np.abs(vel).max(), "max acc", np.abs(acc).max()
    )  # measured: the filter's ceiling and room
    assert np.abs(vel).max() <= MOVE_PEAK_MAX * (1 + 0.02)  # the rig's speed ceiling (the filter's W)
    assert np.abs(acc).max() <= accel.A_LIM * (1 + 0.02)  # the certified cap (the filter's room)
    expect = (
        to_crank("crank", np.full(6, 30.0)) - eng.zero_deg
    )  # (deg: the crank angles of θ = 30, the zero taken out, as the engine sends them)
    assert np.allclose(sent[-1], expect, atol=0.5), (sent[-1], expect)


def test_a_re_target_replaces_the_last_one_and_the_legs_follow_the_new_one():
    m = Machine(state="on", follow=True)
    eng = engine(m)
    tick(eng, 2, dt=1 / 800)
    crank.stream(eng, {"target": 20.0}, 0)
    _commanded(eng, 800, 1 / 800)
    crank.stream(eng, {"target": [10.0, 20, 30, 40, 50, 60]}, 0)  # six thetas, each leg its own
    sent = _commanded(eng, 6000, 1 / 800)
    expect = to_crank("crank", np.array([10.0, 20, 30, 40, 50, 60])) - eng.zero_deg
    assert np.allclose(sent[-1], expect, atol=0.5)


def test_a_stream_is_refused_under_a_move_and_off_the_machine():
    off = engine(Machine(state="off"))
    with pytest.raises(Refused, match="not on"):
        crank.stream(off, {"target": 30.0}, 0)
    on = engine(Machine(state="on"))
    tick(on, 2)
    crank.move(on, {"target": 40.0, "legs": "all"}, 0)  # a move takes the legs
    with pytest.raises(Refused, match="under way"):
        crank.stream(on, {"target": 30.0}, 0)
    with pytest.raises(Refused, match="theta"):
        crank.stream(engine(Machine(state="on")), {"target": 120.0}, 0)
