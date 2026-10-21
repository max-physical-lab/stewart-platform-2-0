"""ident/ball.py: the contact law back from noisy arcs of a hidden one."""

import numpy as np
import pytest

from balance.ball import BALLS
from ident.ball import fit_law
from returning.strike import Law, law as law_of
from returning.strike import strike

BALL = BALLS["golf"]
VN, VT = (0.5, 1.0, 2.0, 3.0, 4.0, 6.0), (0.0, 0.3, 1.0, 2.0)


def throws(truth: Law, sd: float, rng, reps: int = 3):
    v_in, v_out = [], []
    for vn in VN:
        for vt in VT:
            for _ in range(reps):
                v = np.array([vt, 0.0, -vn]) + rng.normal(0, 0.01, 3) * (vt > 0)
                out = strike(v, np.zeros(3), np.array([0.0, 0.0, 1.0]), 0.0, truth, BALL)["v"]
                v_in.append(v)
                v_out.append(out + rng.normal(0, sd, 3))
    return np.array(v_in), np.array(v_out)


@pytest.mark.parametrize("scale,mu", [(1.0, 0.4), (0.94, 0.55), (1.05, 0.3)])
def test_a_hidden_law_is_found_from_noisy_arcs(scale, mu):
    nominal = law_of(BALL)
    truth = Law(nominal.e_v, tuple(scale * np.asarray(nominal.e_val)), nominal.lam, mu, "hidden")
    rng = np.random.default_rng(7)
    v_in, v_out = throws(truth, 0.012, rng)
    rec = fit_law("golf", v_in, v_out)
    got = np.array(rec["e_val"])
    want = np.interp(rec["e_v"], truth.e_v, truth.e_val)
    assert np.abs(got / want - 1).max() < 0.02, (got / want)  # Return: ±2 % for precise hits (measured max 1.3 %)
    # μ is not there to find: a strike's tangential impulse sticks (λ·k/(1+k)·v_t < μ·j_n) in all but a few throws
    # (returning/law.json: slid 1 of 120), so only the residual says the law is right
    assert rec["lam"] == pytest.approx(truth.lam, abs=0.15)
    assert rec["fit"]["law"]["v_rms"] < 0.03  # m/s: what the fitted law leaves
