"""The ball as the MuJoCo world holds it: the free body (`add_ball`), parked until it is placed (`unpark`, `park`), air drag as an
applied force (`Drag`), and the point a tilt turns about (`pivot`). The ball's physical specs are hw/ball.py's."""

from __future__ import annotations

import math
from typing import Any

import mujoco
import numpy as np

from hw.ball import AIR, Ball, damping_ratio
from plant.hit import PARTS, air
from plant.impact import CONDIM

SOLIMP = [0.99, 0.99, 1e-3, 0.5, 2]  # near-hard contact: impedance ~1 at any depth


def add_ball(spec: mujoco.MjSpec, ball: Ball) -> None:
    """A free `ball` body, parked (no weight, no contact) until Plant.place_ball
    puts it on the plate (unpark)."""
    import mujoco  # here, not at the top: importing the ball's data must not load the simulator

    body: Any = spec.worldbody.add_body(name="ball", pos=[0, 0, 1])  # the stubs lack MjsBody's inertial fields
    body.explicitinertial = True
    body.ipos = np.zeros(3)  # unset, MjSpec puts the center of mass at the body's pos
    body.iquat = np.array([1.0, 0, 0, 0])
    body.mass = ball.mass
    body.inertia = np.full(3, ball.inertia)
    body.gravcomp = 1  # parked until Plant.place_ball: weightless, and no contact below
    body.add_freejoint(name="ball")
    body.add_geom(
        name="ball",
        type=mujoco.mjtGeom.mjGEOM_SPHERE,
        size=[ball.radius, 0, 0],
        contype=0,
        conaffinity=0,
        condim=CONDIM,
        priority=1,  # its friction, condim and solref win
        friction=[ball.mu_s, ball.spin, 0.0],  # rolling resistance: plant/rolling.py, not MuJoCo's soft row
        solref=[-(ball.contact_w**2), -2 * damping_ratio(ball.restitution) * ball.contact_w],
        solimp=SOLIMP,
        rgba=[1.0, 0.55, 0.1, 1],
    )


def unpark(m: mujoco.MjModel, ball: Ball | None) -> None:
    """The parked ball joins the world: its weight, its contact with the plate (contype 1) and with
    every other part (conaffinity PARTS)."""
    if ball is None:
        raise ValueError("this plant has no ball")
    g, b = m.geom("ball").id, m.body("ball").id
    m.geom_contype[g], m.geom_conaffinity[g], m.geom_condim[g] = 1, 1 | PARTS, CONDIM
    m.body_contype[b], m.body_conaffinity[b] = 1, 1 | PARTS  # the broadphase filters by body first
    m.body_gravcomp[b] = 0


def park(m: mujoco.MjModel, d: mujoco.MjData, ball: Ball | None) -> None:
    """Back where add_ball left it: at rest 1 m up, weightless, out of contact."""
    if ball is None:
        raise ValueError("this plant has no ball")
    g, b, j = m.geom("ball").id, m.body("ball").id, m.joint("ball")
    m.geom_contype[g] = m.geom_conaffinity[g] = 0
    m.geom_condim[g] = CONDIM  # (an impact's frictionless contact ends: plant/impact.py)
    m.body_contype[b] = m.body_conaffinity[b] = 0
    m.body_gravcomp[b] = 1
    d.qpos[j.qposadr[0] : j.qposadr[0] + 7] = [0, 0, 1, 1, 0, 0, 0]
    d.qvel[j.dofadr[0] : j.dofadr[0] + 6] = 0


class Drag:
    """Air on the ball's center (drag, Magnus lift: plant/hit.py air) as an applied force, plus
    `push`; the ids and the coefficients looked up once (a name lookup per servo step cost more
    than the drag itself)."""

    def __init__(self, m: mujoco.MjModel, ball: Ball):
        j = m.joint("ball")
        self.dof, self.adr, self.body = int(j.dofadr[0]), int(j.qposadr[0]), int(m.body("ball").id)
        self.k = 0.5 * AIR * ball.cd * math.pi * ball.radius**2
        self.km = 0.5 * AIR * math.pi * ball.radius**3
        self.f, self.zero = np.zeros(3), np.zeros(3)

    def __call__(self, d: mujoco.MjData, push=None) -> np.ndarray:
        air(d.qpos, d.qvel, self.dof, self.adr, self.k, self.km, self.zero if push is None else push, self.f)
        d.xfrc_applied[self.body, :3] = self.f
        return self.f


def pivot(plant) -> np.ndarray:
    """The point (plate frame, mm) a tilt turns about: (1+k)·r above the plate top."""
    b = plant.ball
    return np.array([0.0, 0.0, plant.plate_top + (1 + b.k) * b.radius_mm])
