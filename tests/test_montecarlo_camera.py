"""evals/montecarlo.py --latency / --noise: a shifted camera range is a paired comparison (the draws are the same)."""

import argparse

import numpy as np
import pytest

from evals.montecarlo import LATENCY_MS, NOISE_PX, draw, span


def test_the_default_ranges_draw_what_they_always_drew():
    a = draw(np.random.default_rng(5))
    b = draw(np.random.default_rng(5), LATENCY_MS, NOISE_PX)
    assert a[0] == b[0] and a[1] == b[1] and a[2] == b[2]
    assert 0.010 <= a[2].latency <= 0.040 and 0.2 <= a[2].noise_px <= 1.0


def test_a_shifted_range_keeps_the_disturbance_and_the_ball_and_rescales_the_camera():
    for seed in range(5):
        base = draw(np.random.default_rng(seed))
        slow = draw(np.random.default_rng(seed), (20.0, 80.0), (0.4, 2.0))
        assert base[0] == slow[0] and base[1] == slow[1]  # same case, same ball
        assert slow[2].latency == pytest.approx(0.020 + 2 * (base[2].latency - 0.010))
        assert slow[2].noise_px == pytest.approx(0.4 + 2 * (base[2].noise_px - 0.2))


def test_span_parses_lo_colon_hi_and_refuses_the_rest():
    assert span("10:40") == (10.0, 40.0)
    for bad in ("40:10", "-1:5", "7"):
        with pytest.raises((ValueError, argparse.ArgumentTypeError)):
            span(bad)


def test_belief_is_a_host_belief_and_the_report_carries_it():
    from evals.montecarlo import result
    from host.session.host import BELIEFS

    assert "lagged" in BELIEFS
    assert result(0, 0, "", "", [], "command")["belief"] == "command" and result(0, 0, "", "", [])["belief"] == "lagged"
