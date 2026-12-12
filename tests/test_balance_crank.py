"""Balance's commanded crank, read as the runtime guard reads it (host/safety/accel.py guard_readings, evals/scenarios.py metrics),
stays within a plan's room A_PLAN in every named case and through a lost ball's return (#424, #427); unbound, it does not."""

from dataclasses import replace

import pytest

from control.balancer import Balancer
from evals.scenarios import NAMED, TRANSITIONS, run
from host.safety.accel import A_PLAN
from plant.ballbody import pivot

CASES = {**NAMED, **TRANSITIONS}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_crank_stays_within_a_plans_room(name):
    m, _ = run(CASES[name], "golf", seed=1)
    assert m["crank_a_over"] == 0 and m["crank_a_peak"] <= A_PLAN, m
    assert not m["lost"]


class _Unbound(Balancer):
    def bound(self, ik, base, budget: float, v_max: float) -> None:  # the mutant: the law held to the ball alone (as before #424)
        pass


def test_a_fast_shaper_left_unbound_breaks_the_cap():
    """The test above can fail: a shaper ten times faster, without the crank's bound, reads far over the cap."""
    fast = lambda ball, p, ctl: _Unbound(ball.k, pivot(p), replace(ctl, omega=250.0, slew=60.0))
    m, _ = run(NAMED["offset"], "golf", seed=1, duration=1.0, policy=fast)
    assert m["crank_a_peak"] > 2 * A_PLAN
