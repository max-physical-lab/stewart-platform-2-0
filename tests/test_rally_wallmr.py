"""The rally's wall on the default (multi-rate) plant, as the trials run it, at the bench's azimuth 270: the ball off
the wall leaves with the Routh–Coulomb map's velocity and spin (tests/test_rally_wall.py's numpy reference; that
module pins the single-rate plant's bits)."""

import numpy as np

from balance.ball import BALLS
from balance.plant import Plant
from balance.wall import Wall
from tests.test_rally_wall import _reference

WALL = Wall(distance=0.25, azimuth=270.0)  # the face at −y, its normal +y
SPIN = np.array([6.0, 4.0, -15.0])  # rad/s, world


def _state(p: Plant) -> tuple[np.ndarray, np.ndarray]:
    """The ball's world velocity (m/s) and spin (rad/s) now (the plant's view: within a macro, carried to now)."""
    j = p.m.joint("ball")
    da, bb = j.dofadr[0], p.m.body("ball").id
    rd = p.view()
    return rd.qvel[da:da + 3].copy(), rd.xmat[bb].reshape(3, 3) @ rd.qvel[da + 3:da + 6]


def test_the_multirate_plant_bounces_off_the_wall_as_the_map():
    p = Plant("tennis")
    assert p.batches and p.mr.macro > 1  # (the default plant: MuJoCo at macro steps)
    p.set_wall(WALL, [0.0, 0.0, 0.0])
    p.place_ball((0.0, 0.0), 100.0, (300.0, -3000.0, 500.0))
    p.flush()
    o = p.m.joint("ball").dofadr[0]
    p.d.qvel[o + 3:o + 6] = SPIN  # (local = world: no turn yet)
    p.synced = False
    n = WALL.out()
    for _ in range(3000):
        v0, w0 = _state(p)
        p.step()
        v1, w1 = _state(p)
        if n @ v0 < 0 < n @ v1:
            break
    else:
        raise AssertionError("no bounce")
    v_ref, w_ref = _reference(v0, w0, n, BALLS["tennis"], WALL)
    np.testing.assert_allclose(v1, v_ref, atol=1e-2)  # m/s: + up to a macro's gravity, drag and Magnus
    np.testing.assert_allclose(w1, w_ref, atol=0.05)  # rad/s: the air's torque over it
    assert abs(n @ v1 + WALL.e * (n @ v0)) < 1e-2
    assert np.linalg.norm(w1 - w0) > 1.0  # (the wall's friction turned the spin: the map acted, not a mirror)
