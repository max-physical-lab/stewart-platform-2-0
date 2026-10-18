"""balance/stepcost.py runs: its variants build the plant with only the pairs
they keep (or none, or no contacts at all) and time mj_step."""

import mujoco

from balance.plant import Plant
from balance.stepcost import Timed, kind


def test_pair_kinds():
    assert kind("px_cover", "px_rod_yoke0") == "frame"
    assert kind("px_end_plate_a0", "px_top_plate.3") == "frame"  # the plate's pieces are numbered, not legs
    assert kind("px_end_plate_a0", "px_motor_block0") == "same leg"
    assert kind("px_end_plate_a0", "px_motor_block1") == "cross leg"


def test_a_variant_keeps_its_pairs_and_times_the_steps():
    full = Plant(ball=None, powered=False).m
    kinds = [kind(full.geom(int(full.pair_geom1[n])).name, full.geom(int(full.pair_geom2[n])).name)
             for n in range(full.npair)]
    with Timed(lambda k: k == "same leg") as t:
        p = Plant(ball=None, powered=False)
        for _ in range(50):
            p.step()
    assert p.m.npair == kinds.count("same leg") > 0
    assert t.n == 50 and t.us() > 0
    with Timed(lambda k: False, contacts=False):
        q = Plant(ball=None, powered=False)
    assert q.m.npair == 0 and q.m.opt.disableflags & mujoco.mjtDisableBit.mjDSBL_CONTACT
    assert Plant(ball=None, powered=False).m.npair == full.npair  # outside: the model as built
