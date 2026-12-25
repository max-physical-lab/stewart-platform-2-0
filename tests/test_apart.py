"""plant/apart.py: a run without the search for the machine's contacts with itself is the run with it, bit for bit, the ball's contacts
included; and one in which parts do meet does not pass for one."""

import numpy as np
import pytest

from evals import scenarios
from plant.apart import Apart, Touching
from plant.plant import Plant
from twin.proxies import DYN


def test_a_balance_trial_is_the_same_bits_without_the_machines_contacts():
    """The ball bounces on the plate and is balanced: its contacts are simulated either way."""
    case = scenarios.NAMED["drop"]
    m, log = scenarios.run(case, seed=1, duration=1.0, contacts=True)
    n, fast = scenarios.run(case, seed=1, duration=1.0)
    arrays = [k for k in log if isinstance(log[k], np.ndarray)]
    assert {"pose", "ball", "cmd", "joints"} <= set(arrays) and m == n
    assert [k for k in arrays if not np.array_equal(log[k], fast[k], equal_nan=True)] == []


def _hit(apart: bool) -> tuple[Plant, Apart | None, set[str]]:
    """A ball let go above a motor strikes a rod yoke beside it: the plant 0.045 s later, and what the ball has met.
    The plate is rigid on its legs: one that gives takes the blow without a yoke touching its mount."""
    p, met = Plant("golf", give=None), set()
    checked = Apart(p) if apart else None
    g = next(i for i in range(p.m.ngeom) if p.m.geom(i).name.startswith("px_motor_block"))
    x, y, z = p.d.geom_xpos[g] * 1e3
    p.release_ball((x, y, z + 100.0), (0.0, 0.0, 0.0))
    for _ in range(45):
        p.run(p.s + 10)
        p.flush()
        for c in p.d.contact:
            names = {p.m.geom(int(c.geom1)).name, p.m.geom(int(c.geom2)).name}
            assert "ball" in names, names
            met |= names - {"ball"}
    return p, checked, met


def test_the_ball_still_hits_the_parts_and_the_parts_it_drives_together_are_found():
    """The blow closes the 0.3 mm between a leg's rod yoke and its mount 0.047 s in: the same bits up to there, and no further run."""
    (p, _, met), (q, apart, met_free) = _hit(False), _hit(True)
    assert any(n.startswith("px_") for n in met) and met == met_free
    assert np.array_equal(p.d.qpos, q.d.qpos) and np.array_equal(p.d.qvel, q.d.qvel)
    assert apart is not None
    apart.look()
    q.run(q.s + 50)
    q.flush()
    with pytest.raises(Touching, match="px_rod_yoke.* touches px_mount_lower"):
        apart.look()


def test_parts_that_meet_are_found_and_named():
    p = Plant(None)
    apart = Apart(p)
    p.d.qpos[p.a_adr] += np.array([1.5, -1.5] * 3)  # rad: each crank swung into its neighbour
    with pytest.raises(Touching, match="px_.* touches px_.*contacts simulated"):
        apart.tick()
    assert not (p.m.geom_contype & DYN).any()  # (the look puts the search back off)


def test_a_powered_machine_at_home_touches_nothing():
    Apart(Plant(None)).tick()


def test_a_trial_whose_parts_met_is_run_again_with_their_contacts(monkeypatch, caplog):
    looks = []

    def look(self):
        looks.append(self)
        raise Touching("px_a touches px_b")

    monkeypatch.setattr(Apart, "look", look)
    m, _ = scenarios.run(scenarios.NAMED["offset"], duration=0.1)
    assert len(looks) == 1 and "px_a touches px_b" in caplog.text
    assert m["max_r"] > 0
