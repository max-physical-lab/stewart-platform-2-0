"""balance/impact.py through the plant's two steppers and the multi-rate macro: the Python step and the kernel agree through
an impact; the plate's reaction stays on the plate for the macro's bookkeeping (balance/multirate.py `after`: its A refresh
within the ~1.6 ms impact window used to record a bogus MA); a re-hit inside the latch cannot fire the event twice; Balance's
jolts with the ball rolling fire none; the law's stamp covers the files that call the event."""

import numpy as np
import pytest

from balance import impact
from balance import multirate as MR
from balance.plant import Plant
from returning import strike
from tests.helpers import bits

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py); macro 5 is passed explicitly
THROW = ((10.0, 0.0), 8.0, (600.0, 0.0, -1500.0))  # place_ball: x, y mm, height mm, v mm/s: touches down in ~5 ms, oblique


def _throw(**kw) -> Plant:
    p = Plant("golf", **kw)
    p.place_ball(*THROW)
    return p


def test_python_step_and_kernel_agree_through_an_impact():
    ref, fast = _throw(fast=False), _throw()
    left, vmax, z = [], 0.0, fast.m.joint("ball").dofadr[0] + 2
    for s in range(900):
        ref.step()
        fast.step()
        left.append(fast.hits[impact.LEFT] > 0.0)
        vmax = max(vmax, float(fast.d.qvel[z]))
        assert (ref.hits[impact.LEFT] > 0.0) == left[-1], s
        if s % 10 == 9 or left[-1]:
            for name in ("qpos", "qvel"):
                np.testing.assert_allclose(getattr(ref.d, name), getattr(fast.d, name), rtol=1e-9, atol=1e-12,
                                           err_msg=f"{s} {name}")
    assert 8 <= sum(left) <= 40  # the reaction spread over π/ω_d ≈ 1.6 ms = 16 DTs: the event happened, and ended
    assert vmax > 0.8  # the ball left upward: e·|v_n| (≈ 1.2 m/s of 1.5)
    np.testing.assert_allclose(ref.d.xfrc_applied[ref._plate], fast.d.xfrc_applied[fast._plate], atol=1e-12)


def test_the_macro_keeps_the_reaction_on_the_plate_through_its_bookkeeping():
    """A refreshed at every step (A_EVERY 0), every macro closed at once (flush): the physics are the single-rate plant's bits, and
    MA within the impact's window is the machine's, not the reaction's over delta (10³–10⁴× the rest of the run's)."""
    one, p = _throw(macro=1), _throw(macro=5)
    p.mr.MF[MR.A_EVERY] = 0.0
    before, ma = 0.0, []
    for _ in range(120):
        p.step()
        p.flush()  # d at the clock, every macro closed there: the single-rate plant's bits (balance/macro.py)
        one.step()
        if p.hits[impact.LEFT] > 0.0:
            ma.append(np.abs(p.mr.MA).max())
            assert bits(p.d.qpos, one.d.qpos) and bits(p.d.qvel, one.d.qvel)
        elif not ma:
            before = max(before, np.abs(p.mr.MA).max())
    assert before > 0.0 and 8 <= len(ma) <= 40
    assert max(ma) < 2.0 * before, (max(ma), before)


def test_a_rehit_inside_the_latch_cannot_fire_the_event_twice():
    p = _throw()
    while p.hits[impact.LATCH] == 0.0:
        p.step()
    g, j = p.m.geom("ball").id, p.m.joint("ball")
    tc = p.hits[impact.LATCH] / impact.HOLD
    assert p.m.geom_condim[g] == 1 and p.hits[impact.LEFT] > 0.0  # frictionless until it separates
    steps = 0
    while p.hits[impact.LATCH] > 0.0 and steps < 100:  # a hop back: closing again at 2 m/s, clear of the plate, inside the latch
        p.flush()
        p.d.qvel[j.dofadr[0] + 2] = -2.0
        p._forward()
        before = p.hits[impact.LEFT]
        p.step()
        assert p.hits[impact.LEFT] <= before, "the event fired again inside the latch"  # the reaction only runs down
        steps += 1
    assert 0 < steps <= int(np.ceil(impact.HOLD * tc / p._dt)) + 1
    assert p.hits[impact.LATCH] == 0.0 and p.m.geom_condim[g] == impact.CONDIM  # released by the clock: friction back


def test_balance_jolts_with_the_ball_rolling_fire_no_event():
    """The plate dithered about home (a crank step every 2 ms, a force pulse every 7 ms) under a rolling ball, the production
    macro: the ball's normal speed against the plate reaches 10–20 mm/s (V_EVENT is 50), never a touchdown's."""
    p = Plant("golf", macro=5)
    p.place_ball((-20.0, 0.0), 0.0, (120.0, 40.0, 0.0))
    rng, fired, vz = np.random.default_rng(3), 0, 0.0
    for s in range(3000):  # 0.3 s
        if s % 20 == 0:
            p.f5(rng.normal(0, 0.02, 6), 3000, 0)
        if s % 70 == 0:
            p.wrench[:] = [rng.normal(0, 0.8), rng.normal(0, 0.8), rng.normal(0, 1.6), 0.0, 0.0, 0.0]
        p.step()
        st = p.ball_state()
        vz = max(vz, abs(st["vel"][2]))
        fired += p.hits[impact.LATCH] > 0.0 or p.hits[impact.LEFT] > 0.0
    assert fired == 0
    assert 5.0 < vz < 1e3 * impact.V_EVENT  # the jolts were real, and below the event's threshold
    assert np.linalg.norm(st["vel"][:2]) > 20.0 and abs(st["pos"][2]) < 1.0  # still rolling on the plate (mm/s, mm)


def test_the_laws_stamp_covers_the_files_that_call_the_event():
    assert {"balance/multirate.py", "balance/plant.py", "balance/ballworld.py"} <= set(strike.PLANT)
