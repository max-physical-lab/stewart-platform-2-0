"""The wall rally's model pieces without the plant: the period-1 orbit closes, the planner is deadbeat on the next contact
(its strike, flown off the wall, comes back down through the plate's center), the host's filter bounces off the wall as
the planner's flight does, and the unfolded launch is the drag-free flight's exact inverse."""

import json

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from catching.traj import Path
from host.wallflight import WallFlight
from rally import nbwall
from rally.orbit import Setup
from rally.plan import RallyPlanner
from returning.strike import law, normal, strike

BALL = BALLS["tennis"]
SETUP = Setup(Wall(distance=0.3, azimuth=270.0), 0.8)


@pytest.fixture(scope="module")
def cam():
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


@pytest.fixture(scope="module")
def planner(cam):
    return RallyPlanner(BALL, law(BALL), SETUP, cam.center, cam.plate_top, 140.0)


def test_the_orbit_closes(planner):
    o = planner.nominal
    assert abs(o["H"] - SETUP.height) < 1e-3 and o["miss"] < 1e-6
    end = planner.track[int(round(o["tf"] / 1e-3))]
    assert np.linalg.norm(end[:3] * 1e3 - planner.T) < 5.0  # mm: back at the contact after tf (1 ms samples)


def test_the_planner_is_deadbeat_on_the_next_contact(planner):
    o, cd_cl = planner.nominal, nbwall.coeffs(BALL)
    k = int(round((o["t1"] + 0.06) / 1e-3))
    x = planner.track[k]
    for dp in ([0.0, 0.0, 0.0], [40.0, -30.0, 0.0]):  # the ball 50 mm off the orbit: still sent back to the center
        planner.spin = x[6:9]
        rest = tuple(Path(0.0, 0.0).cruise(0.01) for _ in range(3))
        st, info = planner.plan(0.015, rest, 0.0, x[:3] * 1e3 + dp, x[3:6] * 1e3)
        assert st is not None, info
        w = strike(st.v_in * 1e-3, x[6:9], normal(np.radians(st.theta), np.radians(st.phi)),
                   st.u * 1e-3, planner.law, BALL)["w"]
        y = nbwall.at((st.C * 1e-3)[None], (st.v_out * 1e-3)[None], w[None], *cd_cl, 1e-3, np.array([st.tf]), planner.W)[0]
        assert np.linalg.norm(y[:3] * 1e3 - planner.T) < 2.0, (dp, y[:3] * 1e3 - planner.T)


def test_the_filter_bounces_as_the_planner_flies(cam):
    f = WallFlight(cam, BALL, lambda t: (-np.inf, 0.0), wall=SETUP.wall, center=cam.center)
    f.spin = np.array([3.0, -12.0, 1.0])
    x = np.array([cam.center[0] + 5.0, cam.center[1] - 300 + BALL.radius * 1e3 + 1e-9, 900.0, 40.0, -1200.0, 150.0])
    xb, _, w = f._bounce(x, np.eye(6))
    y, ww = x.copy() * 1e-3, f.spin.copy()
    nbwall.bounce(y, ww, nbwall.wall_params(SETUP.wall, cam.center, BALL))
    np.testing.assert_allclose(xb[3:], y[3:] * 1e3, atol=1e-9)
    np.testing.assert_allclose(w, ww, atol=1e-9)


def test_the_unfolded_launch_inverts_the_drag_free_flight():
    W = nbwall.wall_params(SETUP.wall, [0.0, 0.0, 0.0], BALL)
    C, T = np.array([0.01, 0.02, 0.2]), np.array([-0.01, 0.0, 0.25])
    v = nbwall.unfolded(C, T, 0.8, W)
    y = nbwall.at(C[None], v[None], np.zeros((1, 3)), 0.0, 0.0, 1e-4, np.array([0.8]), W[None][0] * [1, 1, 1, 1, 0, 1, 1, 1])
    np.testing.assert_allclose(y[0, :3], T, atol=1e-6)  # (μ_w 0: frictionless, as unfolded assumes)
