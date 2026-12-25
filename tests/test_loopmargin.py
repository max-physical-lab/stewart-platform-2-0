"""How late the balance law's command may be (control/loopmargin.py), against two things that do not use its closed form: the loop's own frequency
response on a fine grid, and the loop run in time with the command that late."""

from __future__ import annotations

import math

import numpy as np
import pytest

from control.balancer import ControlSpec, gains
from control.loopmargin import loop_margin

# the shaper's corner of the REAL balances of 2026-12-24 (the tapes' `law`), a slower and a faster one
CORNERS = (9.0, 18.366, 40.0)
SPECS = (ControlSpec(), ControlSpec(e=8.0, u=60.0))


@pytest.mark.parametrize("omega", CORNERS)
@pytest.mark.parametrize("spec", SPECS)
def test_the_margin_is_the_loops_phase_left_at_its_crossover(spec: ControlSpec, omega: float):
    k = gains(spec, omega)
    s = 1j * np.linspace(0.05, 200.0, 400_000)
    plant = 1 / (s * s)  # the tilt to the ball's place
    c, x1 = (
        spec.calm,
        omega / (s + omega),
    )  # from the feedback's stage x0 to the shaper's first, and once more to the plate
    stages = c * x1**2 / (s + c + c * (k[2] + k[3] * x1 + k[4] * x1**2))  # all three fed back
    loop = (k[0] + k[1] * s) * plant * stages
    (at,) = np.flatnonzero((np.abs(loop[:-1]) > 1) & (np.abs(loop[1:]) <= 1))
    w = s[at].imag
    delay = (np.angle(loop[at]) % (2 * math.pi) - math.pi) / w
    got = loop_margin(k, omega, spec.calm, 0.0)
    assert got.max_command_age_s == pytest.approx(delay, abs=1e-4) and got.period_s == pytest.approx(
        2 * math.pi / w, rel=1e-3
    )


def swing(omega: float, late: float, secs: float) -> np.ndarray:
    """The ball's distance from its target, from 30 mm off, under the law's linear loop with its command reaching the plate `late` s after."""
    spec, dt = ControlSpec(), 5e-4
    k = gains(spec, omega)
    e, v, x0, x1, a = 30.0, 0.0, 0.0, 0.0, 0.0
    sent = [0.0] * (round(late / dt) + 1)
    out = np.empty(round(secs / dt))
    for i in range(len(out)):
        u = -(k[0] * e + k[1] * v + k[2] * x0 + k[3] * x1 + k[4] * a)
        x0, x1, a = x0 + dt * spec.calm * (u - x0), x1 + dt * omega * (x0 - x1), a + dt * omega * (x1 - a)
        sent.append(a)
        v += dt * sent.pop(0)
        e += dt * v
        out[i] = abs(e)
    return out


@pytest.mark.parametrize("omega", CORNERS)
def test_a_ball_comes_to_rest_just_inside_the_margin_and_swings_wider_just_past_it(omega: float):
    m = loop_margin(gains(ControlSpec(), omega), omega, ControlSpec().calm, 0.0)
    turn = round(m.period_s / 5e-4)
    for part, settles in ((0.93, True), (1.07, False)):
        r = swing(omega, part * m.max_command_age_s, 12 * m.period_s)
        late, early = r[-2 * turn :].max(), r[-8 * turn : -6 * turn].max()
        assert bool(late < early) is settles, (part, early, late)


def test_the_drives_lag_is_taken_off_the_margin():
    k, calm = gains(ControlSpec(), 18.366), ControlSpec().calm
    alone, driven = loop_margin(k, 18.366, calm, 0.0), loop_margin(k, 18.366, calm, 0.015)
    assert (
        driven.max_command_age_s == pytest.approx(alone.max_command_age_s - 0.015) and driven.period_s == alone.period_s
    )
