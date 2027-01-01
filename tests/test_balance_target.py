"""`target` (host/served/realtarget.py): the running Balance rests the ball where it is told, within the reach; beyond it the
approach takes the estimate past the edge margin (the reach is a rule that binds, not a cap of its own)."""

import threading
from types import SimpleNamespace

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.balltests import CENTRE, Program, program
from evals.perturb import Perturb
from evals.scenarios import TRANSITIONS, run
from host.base.ballscore import RAIL_MM
from host.contract.verbtable import VERBS as verbs
from host.served import realcmd, realtarget
from host.served.realtarget import plate_radius_mm
from host.session.ballplay import Play
from host.session.modes import Balance
from host.session.simtrial import lag
from hw.ballsample import resolve
from hw.camera import Camera
from plant.ballbody import pivot
from plant.plant import Plant
from tests.livestub import live_stub, session_stub


@pytest.fixture(scope="module")
def plant():
    return Plant("golf")


def _live(plant, mode: str, policy):
    host = SimpleNamespace(mode=SimpleNamespace(policy=policy))
    s = session_stub(ready=lambda: (plant, None), mode=mode, host=host, runner=SimpleNamespace(lock=threading.RLock()))
    return live_stub(session=s)


def test_the_reach_is_the_plate_less_the_edge_margin_and_the_approach(plant):
    assert realtarget.reach_mm(plant) == pytest.approx(
        plate_radius_mm(plant) - realtarget.EDGE_MARGIN_MM - realtarget.APPROACH_MM
    )
    assert realtarget.reach_mm(plant) == pytest.approx(105.0)
    # an approach that keeps the margin keeps off the rail
    assert plate_radius_mm(plant) - realtarget.EDGE_MARGIN_MM == pytest.approx(RAIL_MM)


def test_the_verb_moves_a_running_balance_and_refuses_what_it_cannot(plant):
    law = Balancer(0.4, (0.0, 0.0, 60.0), 12.0, ControlSpec())
    live = _live(plant, "balance", law)
    handler = verbs.handler_for(realcmd.REAL_HANDLERS, {"type": "target"})
    assert handler is not None
    handler(live, 1, {"type": "target", "x": -60.0, "y": 40.0})
    np.testing.assert_array_equal(law.r, [-60.0, 40.0])
    with pytest.raises(ValueError, match="out; the reach is 105.0 mm"):
        handler(live, 1, {"type": "target", "x": 100.0, "y": 40.0})
    with pytest.raises(ValueError, match="not a point"):
        handler(live, 1, {"type": "target", "x": float("nan"), "y": 0.0})
    with pytest.raises(ValueError, match="not a point"):
        handler(live, 1, {"type": "target", "x": 10.0})
    np.testing.assert_array_equal(law.r, [-60.0, 40.0])  # refused: nothing changed
    with pytest.raises(ValueError, match="Balance is not running"):
        handler(_live(plant, "idle", law), 1, {"type": "target", "x": 0.0, "y": 0.0})


def test_a_balance_that_puts_its_ball_down_takes_no_target(plant):
    """Its ball would be carried off the centre again, and the plate let go under it when the wait is over."""
    law = Balancer(0.4, (0.0, 0.0, 60.0), 12.0, ControlSpec())
    live = _live(plant, "balance", law)
    live.session.host.mode = mode = Balance(law, 0.4, 21.0, Camera(plant.rig), log=False)
    realtarget.target(live, 1, {"type": "target", "x": -60.0, "y": 40.0})
    mode.end()
    with pytest.raises(ValueError, match="ending"):
        realtarget.target(live, 1, {"type": "target", "x": 100.0, "y": 0.0})
    np.testing.assert_array_equal(law.r, CENTRE)


def test_a_ball_test_takes_no_target_but_its_own(plant):
    """One from outside would send the ball off the test's path or its push's place, and the run would be judged as the law's failure."""
    law = Balancer(0.4, (0.0, 0.0, 60.0), 12.0, ControlSpec())
    live = _live(plant, "balance", law)
    live.session.host.mode = mode = Balance(law, 0.4, 21.0, Camera(plant.rig), log=False)
    mode.play = Play(program("G1", 0), law, lambda t: None, lambda x, y: None, lambda t, v: None)
    with pytest.raises(ValueError, match="test G1 is running"):
        realtarget.target(live, 1, {"type": "target", "x": 60.0, "y": 0.0})
    np.testing.assert_array_equal(law.r, CENTRE)


def _approach(case: dict) -> tuple[dict, float]:
    m, log = run(case, "golf", seed=1)
    after = log["t"] >= case["at"]
    return m, float(np.nanmax(np.hypot(*log["est_pos"][after].T)))


def test_a_target_at_the_reach_settles_inside_the_edge_margin(plant):
    assert np.hypot(*TRANSITIONS["reach"]["to"]) <= realtarget.reach_mm(plant)  # the verb would take it
    m, est = _approach(TRANSITIONS["reach"])
    assert m["settle"] is not None and not m["lost"] and m["crank_a_over"] == 0, m
    assert est <= plate_radius_mm(plant) - realtarget.EDGE_MARGIN_MM, est


def test_beyond_the_reach_the_approach_breaks_s2(plant):
    """The test above can fail: 20 mm past the reach (125 mm), the same approach takes the estimate past the edge margin."""
    u = np.array(TRANSITIONS["reach"]["to"]) / np.hypot(*TRANSITIONS["reach"]["to"])
    m, est = _approach({**TRANSITIONS["reach"], "to": list(u * 125.0)})
    assert est > plate_radius_mm(plant) - realtarget.EDGE_MARGIN_MM, (m, est)


@pytest.mark.parametrize("name", ["again", "hurried"])
def test_a_target_told_while_the_ball_rolls_on_a_leaning_plate_never_sends_it_to_the_rail(plant, name):
    """The way planned there with an axis's share of the plate threw the ball off it, up to 4 m out (#1911)."""
    _, log = run(TRANSITIONS[name], "tennis", seed=0)
    out = float(np.hypot(*log["pos"].T).max())
    assert out < plate_radius_mm(plant) - realtarget.EDGE_MARGIN_MM, out


def test_targets_told_before_the_ball_arrives_keep_it_off_the_rail_on_the_bench_too(plant):
    """Across the whole reach and back every 0.5 s, with REAL's cone and the camera's stamps 10 ms off: a way begun anew from the ball at each
    target takes it over the edge at the third."""
    far = TRANSITIONS["reach"]["to"]
    back = [-x for x in far]
    orders = tuple((0.5 * n, x, y) for n, (x, y) in enumerate([back, far, back, far]))
    case = {"kind": "test", "program": Program("across", 0, 2.0, orders)}

    def bench(nominal, p, control, cone):
        return Balancer(nominal.k, pivot(p), 19.511, control, lag=lag("tennis"))

    _, log = run(case, "tennis", seed=0, perturb=Perturb(stamp_ms=10.0), policy=bench, truth=resolve("tennis:relief=0"))
    out = float(np.hypot(*log["pos"].T).max())
    assert out < plate_radius_mm(plant) - realtarget.EDGE_MARGIN_MM, out
