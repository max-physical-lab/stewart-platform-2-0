"""balance/impact.py in the full plant: a touchdown follows the Routh–Coulomb law with e_x (rl/impacts.py routh) on
v_n, v_t and ω·r within 5 % (G0's bar), gripping and sliding; a rolling ball never fires the event (Balance's contact
stays MuJoCo's)."""

import numpy as np
import pytest

from balance import impact
from balance.plant import Plant
from rl.impactfull import run
from rl.impactrl import analytic


@pytest.mark.parametrize("ball", ["golf", "pingpong"])
def test_touchdown_is_routh_with_ex(ball):
    cases = [{"ball": ball, "plate": "tilt4", "vz": 2.4, "vh": 1.0, "wr": 0.0},  # grips
             {"ball": ball, "plate": "tilt4", "vz": 1.0, "vh": 0.5, "wr": -1.0}]  # slides (μ-limited)
    for rec in run(ball, "tilt4", cases):
        a, d = rec["m"], analytic(rec)
        assert a["vn_out"] == pytest.approx(d["vn_out"], rel=0.05)
        for k in ("vt_out", "wr_out"):
            assert abs(a[k] - d[k]) <= 0.05 * d["slip_in"], (rec["case"], k, a[k], d[k])


def test_rolling_never_fires():
    p = Plant("golf")
    p.place_ball((0.0, 0.0), 0.0, (300.0, 0.0, 0.0))
    g = p.m.geom("ball").id
    for _ in range(3000):  # 0.3 s rolling on the held plate
        p.step()
        assert p.hits[impact.LATCH] == 0.0 and p.m.geom_condim[g] == impact.CONDIM
    s, b = p.ball_state(), p.ball
    assert b is not None
    assert abs(s["vel"][0] - b.radius * 1e3 * s["spin"][1]) < 2.0  # mm/s: rolling, not sliding
    assert np.linalg.norm(s["vel"][:2]) > 100.0
