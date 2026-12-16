"""plant/multirate.py: the plant with MuJoCo at a macro step of K DTs.

- macro 1 is the single-rate plant bit for bit, and so is a macro-5 plant whose every macro runs fine;
- the trajectory does not depend on how the steps are handed to the kernel (one run, or one step a
  call) nor on reads between them (Plant.view, cranks);
- within a coarse macro the encoders read the predicted shafts, the reads carry d to now, `flush`
  closes the macro, and the corrector's gap stays small; snapshot/restore round-trips;
- MuJoCo steps K times fewer when nothing fast is near."""

import numpy as np

from plant import multirate as MR
from plant.plant import Plant
from tests.helpers import bits


def _drive(p, n=3000, every=1, look=False):
    """A sine on every drive (F5 each ms), stepped `every` steps a call; `look`: read it between calls."""
    rng = np.random.default_rng(3)
    amp = rng.uniform(0.5, 1.5, 6)
    while p.s < n:
        if p.s % 10 == 0:
            p.f5(amp * np.sin(2 * np.pi * 4 * p.t), 3000, 0)
        p.run(min(p.s + every, (p.s // 10 + 1) * 10))
        if look:
            p.view()
            p.cranks()
            p.pose()
    return p


def test_macro_one_and_an_all_fine_macro_are_the_single_rate_plant():
    a, c = Plant("golf", macro=1), Plant("golf", macro=5)
    c.mr.MF[MR.REST_V] = 0.0  # the ball at the plate never rests: every macro fine (A measured all along)
    for p in (a, c):
        p.place_ball((10.0, 0.0), 0.0)
        _drive(p, 1000)
    assert bits(a.d.qpos, c.d.qpos) and bits(a.d.qvel, c.d.qvel)
    st = c.mr.stats()
    assert st["coarse"] == 0 and st["fine"] == 1000 and st["a_refresh"] >= 20
    b = _drive(Plant(None, macro=5), 1000)
    assert b.mr.stats()["coarse"] > 190  # no ball: all coarse but the first (A unknown)


def test_the_trajectory_does_not_depend_on_the_calls_or_the_reads():
    a, b = _drive(Plant(None, macro=5), every=10), _drive(Plant(None, macro=5), every=1, look=True)
    for p in (a, b):
        p.flush()
    assert bits(a.d.qpos, b.d.qpos) and bits(a.d.qvel, b.d.qvel) and bits(a.d.qacc_warmstart, b.d.qacc_warmstart)
    assert a.mr.stats() == b.mr.stats()


def test_within_a_macro():
    p, one = _drive(Plant(None, macro=5), 2003), _drive(Plant(None, macro=1), 2003)
    mr = p.mr
    assert 0 < mr.pending() < 5 and p.mr.lag() == mr.pending() * p._dt
    q, _ = p.cranks()
    assert bits(q, mr.MV[MR.QP]) and not bits(q, p.d.qpos[p.a_adr])  # the encoders: the predicted shafts
    assert np.abs(q - one.cranks()[0]).max() < 5e-5  # rad of crank (2.5e-5: 0.0014°), against the single-rate plant
    pose = p.pose()  # d carried to now
    assert np.abs(pose - one.pose()).max() < 2e-3
    p.flush()
    assert mr.pending() == 0 and np.abs(p.pose() - pose).max() < 1e-4 and np.abs(p.cranks()[0] - q).max() < 1e-6
    st = mr.stats()
    assert st["mj_steps"] < 0.3 * p.s and st["gap_max"] < 2e-3  # motor rad


def test_snapshot_and_restore():
    p = _drive(Plant(None, macro=5), 1003)
    assert p.mr.pending()
    snap = p.snapshot()  # the pending macro first
    assert p.mr.pending() == 0 and snap[0] == p.s == 1003
    _drive(p, 1500)
    p.restore(*snap[:4])
    assert p.s == 1003 and p.mr.pending() == 0 and p.mr.MI[MR.AOK] == 0
    assert bits(p.d.qpos, snap[1])
    _drive(p, 1100)
    assert p.mr.MI[MR.AOK] == 1  # a fine macro first, A measured anew, then coarse


def test_the_resting_ball_and_a_drop():
    p = Plant("golf", macro=5)
    p.place_ball((10.0, 0.0), 0.0)
    p.advance(0.2)
    s0 = p.mr.stats()
    p.advance(0.4)
    s1 = p.mr.stats()
    assert s1["coarse"] - s0["coarse"] > 350  # resting: coarse, 3 mj_steps each (REST_W)
    assert abs(p.ball_state()["pos"][2]) < 0.01
    p.place_ball((0.0, 0.0), 30.0)  # a drop: the impact fine (hit.py's sub-steps), then resting again
    p.advance(1.8)  # its bounces die out (e 0.78 from 0.77 m/s: ~0.6 s)
    s2 = p.mr.stats()
    assert s2["fine"] - s1["fine"] > 20 and abs(p.ball_state()["pos"][2]) < 0.05


def _rest_pair(**place):
    """A plant that leaves steps out at rest and one that steps them all (STILL_V 0: nothing is ever quiet)."""
    a, b = Plant("golf", macro=5), Plant("golf", macro=5)
    b.mr.MF[MR.STILL_V] = 0.0
    for p in (a, b):
        if place:
            p.place_ball(**place)
    return a, b


def test_at_rest_the_steps_are_left_out_and_nothing_moves_for_it():
    a, b = _rest_pair()
    for p in (a, b):
        p.advance(2.0)  # the released platform settles onto its gearboxes' hold
    s0a, s0b = a.mr.stats(), b.mr.stats()
    for p in (a, b):
        p.advance(4.0)
    sa, sb = ({k: p.mr.stats()[k] - s0[k] for k in ("held", "coarse", "mj_steps")} for p, s0 in ((a, s0a), (b, s0b)))
    assert (
        sb["held"] == 0 and sa["held"] > 0.9 * sa["coarse"] and sa["mj_steps"] < 0.1 * sb["mj_steps"]
    )  # (#794: the idle cost)
    assert (
        np.abs(a.d.qpos - b.d.qpos).max() < 2e-6
    )  # rad / m: the released drives' soft-friction creep (9e-5 in 2 s) goes on either way
    assert abs(a.d.time - b.d.time) < 1e-9 and a.s == b.s


def test_a_command_after_a_rest_moves_at_once_as_a_machine_that_never_rested_does():
    a, b = _rest_pair()
    for p in (a, b):
        p.advance(1.0)
    assert a.mr.stats()["held"] > 0
    for p in (a, b):
        p.f5(np.full(p.n, 0.5), 3000, 0)
    worst, held = 0.0, None
    for ms in range(400):  # 0.4 s of the move and its end, every ms
        for p in (a, b):
            p.advance(p.t + 1e-3)
        worst = max(worst, np.abs(a.cranks()[0] - b.cranks()[0]).max())
        if ms == 5:  # (the drives answer a command within a few macros: until then the machine is still at rest)
            held = a.mr.stats()["held"]
        if ms == 100:
            assert a.mr.stats()["held"] == held  # moving: every step taken
    assert np.abs(a.cranks()[0] - a.q0).max() > 0.02  # it did move
    assert worst < 2e-6  # rad of crank


def test_a_ball_that_is_set_rolling_very_slowly_is_not_held():
    a, b = _rest_pair(xy_mm=(10.0, 0.0))
    for p in (a, b):
        p.advance(1.0)
        p.kick((4.0, 0.0))  # mm/s: a touch, rolling to a stop
        p.advance(p.t + 1.0)
    assert np.abs(a.ball_state()["pos"][:2] - b.ball_state()["pos"][:2]).max() < 0.05  # mm
