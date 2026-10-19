"""balance/multirate.py: the plant with MuJoCo at a macro step of K DTs.

- macro 1 is the single-rate plant bit for bit, and so is a macro-5 plant whose every macro runs fine;
- the trajectory does not depend on how the steps are handed to the kernel (one run, or one step a
  call) nor on reads between them (Plant.view, cranks);
- within a coarse macro the encoders read the predicted shafts, the reads carry d to now, `flush`
  closes the macro, and the corrector's gap stays small; snapshot/restore round-trips;
- MuJoCo steps K times fewer when nothing fast is near."""

import numpy as np

from balance import multirate as MR
from balance.plant import Plant


def _bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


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
    assert _bits(a.d.qpos, c.d.qpos) and _bits(a.d.qvel, c.d.qvel)
    st = c.mr.stats()
    assert st["coarse"] == 0 and st["fine"] == 1000 and st["a_refresh"] >= 20
    b = _drive(Plant(None, macro=5), 1000)
    assert b.mr.stats()["coarse"] > 190  # no ball: all coarse but the first (A unknown)


def test_the_trajectory_does_not_depend_on_the_calls_or_the_reads():
    a, b = _drive(Plant(None, macro=5), every=10), _drive(Plant(None, macro=5), every=1, look=True)
    for p in (a, b):
        p.flush()
    assert _bits(a.d.qpos, b.d.qpos) and _bits(a.d.qvel, b.d.qvel) and _bits(a.d.qacc_warmstart, b.d.qacc_warmstart)
    assert a.mr.stats() == b.mr.stats()


def test_within_a_macro():
    p, one = _drive(Plant(None, macro=5), 2003), _drive(Plant(None, macro=1), 2003)
    mr = p.mr
    assert 0 < mr.pending() < 5 and p._lag() == mr.pending() * p._dt
    q, _ = p.cranks()
    assert _bits(q, mr.MV[MR.QP]) and not _bits(q, p.d.qpos[p.a_adr])  # the encoders: the predicted shafts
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
    assert _bits(p.d.qpos, snap[1])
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


def test_a_base_shake_ending_within_a_macro_leaves_g_as_it_was():
    p = _drive(Plant(None, macro=5), 1000)
    g = p.m.opt.gravity.copy()
    rows = np.zeros((7, 9))
    rows[:, 6] = 2.0  # m/s² of the base along x, 7 steps: it stops within a coarse macro
    p.ext.start(p.s, rows, 1, base=True)
    _drive(p, 1200)
    p.flush()
    assert p.mr.stats()["coarse"] > 0 and _bits(p.m.opt.gravity, g)
