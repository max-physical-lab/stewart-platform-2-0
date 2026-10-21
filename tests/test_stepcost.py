"""balance/stepcost.py runs: its variants build the plant with or without the
parts' contacts (or no contacts at all) and time mj_step."""

import mujoco

from balance.plant import Plant
from balance.stepcost import Timed
from twin.proxies import DYN


def test_a_variant_keeps_its_contacts_and_times_the_steps():
    full = Plant(ball=None, powered=False).m
    px = [i for i in range(full.ngeom) if full.geom(i).name.startswith("px_")]
    assert px and all(full.geom_contype[i] & DYN for i in px)
    with Timed(parts=False) as t:
        p = Plant(ball=None, powered=False)
        for _ in range(50):
            p.step()
    assert not (p.m.geom_contype & DYN).any() and not (p.m.geom_conaffinity & DYN).any()
    assert t.n == 50 and t.us() > 0
    with Timed(parts=False, contacts=False):
        q = Plant(ball=None, powered=False)
    assert q.m.opt.disableflags & mujoco.mjtDisableBit.mjDSBL_CONTACT
    assert all(Plant(ball=None, powered=False).m.geom_contype[i] & DYN for i in px)  # outside: as built
