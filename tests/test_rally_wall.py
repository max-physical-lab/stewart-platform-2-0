"""The rally's wall (balance/wall.py): the Python plant step and the kernel agree through a bounce, bit for bit; the
event is the Routh–Coulomb map (a numpy reference, and rally/nbwall.py's, the planner's); the planner's flight
crosses it where the plant does; no wall, no event."""

import numpy as np
import pytest

from balance import wall as W
from balance.ball import BALLS
from balance.plant import Plant
from balance.wall import Wall
from rally import nbwall
from tests.helpers import bits

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)
WALL = Wall(distance=0.25, azimuth=0.0)
THROW = ((0.0, 0.0), 100.0, (3000.0, 400.0, 500.0))  # place_ball: off the plate toward the wall in ~70 ms


def _throw(wall: Wall | None = WALL, **kw) -> Plant:
    p = Plant("tennis", **kw)
    p.set_wall(wall, [0.0, 0.0, 0.0])
    p.place_ball(*THROW)
    p.d.qvel[p.m.joint("ball").dofadr[0] + 3:][:3] = [5.0, -20.0, 8.0]  # spinning (local = world: no turn yet)
    return p


def _reference(v, w, n, ball, wall):
    """The map in numpy (balance/wall.py head), world vectors."""
    r, k = ball.radius, ball.k
    c = v + np.cross(w, -r * n)
    vn = c @ n
    s = c - vn * n
    jn = (1 + wall.e) * -vn
    P = -(1 + wall.ex) * k / (1 + k) * s
    if np.linalg.norm(P) > wall.mu * jn:
        P *= wall.mu * jn / np.linalg.norm(P)
    return v + jn * n + P, w + np.cross(-r * n, P) / (k * r * r)


def test_python_step_and_kernel_agree_through_a_bounce():
    ref, fast = _throw(fast=False), _throw()
    o = fast.m.joint("ball").dofadr[0]
    fired = 0
    for s in range(1200):
        v0 = fast.d.qvel[o].copy()
        ref.step()
        fast.step()
        fired += v0 > 0 > fast.d.qvel[o]
        if s % 50 == 49 or fired:
            assert bits(ref.d.qpos, fast.d.qpos) and bits(ref.d.qvel, fast.d.qvel), s
    assert fired == 1


def test_the_event_is_the_routh_coulomb_map_and_the_planners():
    p = _throw()
    o, a = p.m.joint("ball").dofadr[0], p.m.joint("ball").qposadr[0]
    ball = BALLS["tennis"]
    for _ in range(1200):
        v0, q0 = p.d.qvel[o:o + 6].copy(), p.d.qpos[a:a + 7].copy()
        p.step()
        if v0[0] > 0 > p.d.qvel[o]:
            break
    else:
        raise AssertionError("no bounce")
    from scipy.spatial.transform import Rotation
    Rm = Rotation.from_quat([*q0[4:], q0[3]]).as_matrix()  # (MuJoCo w, x, y, z)
    n = WALL.out()
    v1, w1 = _reference(v0[:3], Rm @ v0[3:], n, ball, WALL)
    x = np.concatenate([q0[:3], v0[:3]])
    ww = Rm @ v0[3:]
    nbwall.bounce(x, ww, nbwall.wall_params(WALL, [0.0, 0.0, 0.0], ball))
    np.testing.assert_allclose(x[3:], v1, atol=1e-12)
    np.testing.assert_allclose(ww, w1, atol=1e-9)
    np.testing.assert_allclose(p.d.qvel[o:o + 3], v1, atol=2e-3)  # + one step of gravity, drag and Magnus
    assert v1[0] == pytest.approx(-WALL.e * v0[0], rel=1e-9)


def test_the_planners_flight_crosses_where_the_plant_does():
    p = _throw()
    a, o = p.m.joint("ball").qposadr[0], p.m.joint("ball").dofadr[0]
    p.step()
    x0, v0 = p.d.qpos[a:a + 3].copy(), p.d.qvel[o:o + 3].copy()
    ball = BALLS["tennis"]
    cd, cl = nbwall.coeffs(ball)
    from scipy.spatial.transform import Rotation
    q = p.d.qpos[a + 3:a + 7]
    w0 = Rotation.from_quat([*q[1:], q[0]]).as_matrix() @ p.d.qvel[o + 3:o + 6]
    tr = nbwall.track(x0, v0, w0, cd, cl, 1e-4, 1500, nbwall.wall_params(WALL, [0.0, 0.0, 0.0], ball))
    for _ in range(1500):
        p.step()
    np.testing.assert_allclose(p.d.qpos[a:a + 3], tr[-1, :3], atol=1.5e-3)


def test_no_wall_no_event():
    p, q = _throw(wall=None), _throw(wall=Wall(distance=5.0))
    for _ in range(1200):
        p.step()
        q.step()
    assert bits(p.d.qvel, q.d.qvel)
    assert p.ball_consts()[0][W.ON] == 0.0
