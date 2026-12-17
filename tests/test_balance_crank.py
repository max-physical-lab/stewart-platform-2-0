"""Balance's commanded crank, read as the runtime guard reads it (host/safety/accel.py guard_readings, evals/scenarios.py metrics),
stays within a plan's room A_PLAN in every named case and through a lost ball's return (#424, #427); unbound, it does not."""

import pytest

from control.balancer import Balancer
from core.angle import DEG
from core.units import G_MM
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
    def bound(
        self, ik, base, budget: float, v_max: float
    ) -> None:  # the mutant: shaped by hand, not by the crank (as before #424)
        # 120 deg/s, not 60: the peak is linear in the rate (60: 1.97 A_PLAN, 120: 3.95; seeds 1-3, #1288)
        self.shape(250.0, G_MM / (1 + self.k) * 120.0 * DEG)


def test_a_fast_shaper_left_unbound_breaks_the_cap():
    """The test above can fail: a shaper more than ten times faster than the crank's corner, left unbound,
    reads far over the cap. Its peak is linear in the rate bound (60 deg/s read 1.97 A_PLAN, #1288)."""
    fast = lambda ball, p, ctl, cone: _Unbound(ball.k, pivot(p), cone, ctl)
    m, _ = run(NAMED["offset"], "golf", seed=1, duration=1.0, policy=fast)
    assert m["crank_a_peak"] > 2 * A_PLAN
