"""Balls: physical constants, the MuJoCo body, air drag.

Every value but size and mass is ASSUMED until measured on the real plate
(docs/simulation.md lists the experiment for each):
- restitution e: ball dropped on the plate held at home, bounce height ratio
  = e². The contact is a linear spring-damper (MuJoCo solref in its direct
  form −k, −b, both per unit mass) at a fixed natural frequency CONTACT_W,
  with the damping ratio that rebounds at e: ζ = −ln e / √(π² + ln² e).
  Not solref's (timeconst, dampratio) form: its stiffness grows as 1/ζ², so a
  bouncy ball's contact rings faster than the 1e-4 s step can follow (a
  ping-pong ball gains energy on every bounce). On the servo-held plate the
  heavier golf ball rebounds a little lower (the plate gives); tests measure it.
- kinetic friction μ and tangential restitution e_x (the impact map, plant/impact.py: e_x = −(contact-point
  slip out)/(slip in) of a ball that grips): golf μ 0.18, e_x 0.1 (Cross, Am. J. Phys. 70, 1093 (2002):
  golf ball on polished granite, μ the mean of sliding bounces, e_x "about 0.1 when the ball grips");
  ping-pong μ 0.25, e_x 0 (the table law of Nakashima et al., JSME 2010, used by Conti et al.,
  arXiv:2606.28805 (2026): μ 0.25, grip to rolling). The plate is PMMA, not granite or a table: ASSUMED alike
  (hard, smooth). Static friction μ_s (MuJoCo's contact friction: the rolling ball's grip, ≥ μ): placeholder 0.4.
  MuJoCo has one coefficient, so a ball skidding in sustained contact (a flick) slides at μ_s, not μ. Rolling
  needs μ_s ≥ k/(1+k)·tan θ: 0.08 golf, 0.11 ping-pong at 15°; the balancer's jolts need more (at μ_s 0.18 golf
  micro-slips past multirate REST_S: 20× the fine steps, +6 % a Balance tick).
- rolling friction (m: resisting torque = coefficient × normal force) and
  torsional friction (m): coast-down and spin-down on the level plate.
- drag: ½ρ·Cd·A·|v|·v with Cd 0.47 (smooth sphere, Re 10³–10⁵); a ping-pong
  ball (2.7 g) loses ~12 % of its weight to drag at 3 m/s, a golf ball ~1 %;
  Magnus lift from its spin (plant/hit.py, plant/flight.py).
- contact time: Hertzian τ(v) on a rigid face (tau at tau_v): the contact
  spring of a fast impact is stiffened to it (plant/hit.py).
Inertia I = k·m·r² about any axis: k = 2/5 solid, 2/3 thin shell.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from plant.hit import PARTS, air
from plant.impact import CONDIM

if TYPE_CHECKING:  # (the ball's data and the host's strike law need no MuJoCo: only `add_ball` builds a model)
    import mujoco

AIR = 1.2  # kg/m³
CONTACT_W = 2000.0  # rad/s: contact natural frequency (ω·dt = 0.2; contact lasts π/ω ≈ 1.6 ms)
SOLIMP = [0.99, 0.99, 1e-3, 0.5, 2]  # near-hard contact: impedance ~1 at any depth


@dataclass(frozen=True)
class Ball:
    name: str
    radius: float  # m
    mass: float  # kg
    k: float  # I = k·m·r²
    restitution: float
    mu: float = 0.4  # kinetic: the impact map's (plant/impact.py)
    ex: float = 0.0  # tangential restitution of a gripping impact (plant/impact.py)
    mu_s: float = 0.4  # static: MuJoCo's contact friction (rolling, resting)
    roll: float = 2e-5  # m; rolling resistance coefficient = roll / radius
    spin: float = 1e-4  # m
    cd: float = 0.47
    tau: float = 1.0e-3  # s: contact time on a rigid face at tau_v m/s (Hertzian ∝ v^-1/5; plant/hit.py)
    tau_v: float = 8.0
    contact_w: float = CONTACT_W  # rad/s: the contact spring at and below plant/hit.py V_SOFT, the floor above it

    @property
    def inertia(self) -> float:
        return self.k * self.mass * self.radius ** 2

    @property
    def radius_mm(self) -> float:
        return self.radius * 1e3  # the unit of the wire and the recordings (their key "radius" is in mm)


def shell_k(radius: float, wall: float) -> float:
    """k of a hollow sphere with a wall of the given thickness."""
    a = 1 - wall / radius
    return 2 / 5 * (1 - a ** 5) / (1 - a ** 3)


BALLS = {
    # ITTF: 40 mm, 2.7 g, 0.4 mm wall; bounces 23 cm from 30.5 cm on steel: e ≈ 0.87
    "pingpong": Ball("pingpong", 0.020, 0.0027, shell_k(0.020, 0.0004), 0.87, mu=0.25, ex=0.0, tau=1.0e-3, tau_v=8.0),
    # USGA: ≥ 42.67 mm, ≤ 45.93 g; core + cover taken as uniform; low-speed e on a hard plate
    # contact times ASSUMED (3417ee79^:catching/drop.py): golf 0.45 ms at 40 m/s, ping-pong 1.0 ms at 8 m/s
    "golf": Ball("golf", 0.042672 / 2, 0.04593, 2 / 5, 0.80, mu=0.18, ex=0.1, tau=0.45e-3, tau_v=40.0),
    # ITF Rules of Tennis, Appendix I (type 2): 56.0–59.4 g, 6.54–6.86 cm, dropped 254 cm onto concrete rebounds
    # 135–147 cm (e 0.73–0.76): the middles. I = 0.55·m·r² (Brody, Cross, Lindsey 2002, The Physics and Technology of
    # Tennis). ASSUMED until measured (docs/bringup.md §5): μ 0.5 and e_x 0 on the PMMA plate (felt that grips: Cross,
    # Am. J. Phys. 70, 482 (2002), a tennis ball's horizontal restitution ≈ 0 when it grips); μ_s 0.6; Cd 0.55 (Mehta &
    # Pallis 2001, Sports Eng. 4, 177: fuzzy ball, Re 10⁵); contact ~5 ms on a rigid face (Cross 1999, Sports Eng. 2,
    # 23) and soft below that: its own spring, not CONTACT_W, at low speed (contact_w 400 rad/s ≈ π/τ(1 m/s)); rolling C_rr ~0.02.
    "tennis": Ball("tennis", 0.0335, 0.0577, 0.55, 0.75, mu=0.5, ex=0.0, mu_s=0.6, roll=6e-4, cd=0.55,
                   tau=5.0e-3, tau_v=10.0, contact_w=400.0),
}


def damping_ratio(e: float) -> float:
    """Damping ratio of a linear spring-damper that rebounds with restitution e."""
    if not 0 < e < 1:
        raise ValueError(f"restitution {e}: need 0 < e < 1")
    return -math.log(e) / math.sqrt(math.pi ** 2 + math.log(e) ** 2)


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
    body.add_geom(name="ball", type=mujoco.mjtGeom.mjGEOM_SPHERE, size=[ball.radius, 0, 0],
                  contype=0, conaffinity=0, condim=CONDIM, priority=1,  # its friction, condim and solref win
                  friction=[ball.mu_s, ball.spin, ball.roll],
                  solref=[-ball.contact_w ** 2, -2 * damping_ratio(ball.restitution) * ball.contact_w], solimp=SOLIMP,
                  rgba=[1.0, 0.55, 0.1, 1])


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
    d.qpos[j.qposadr[0]:j.qposadr[0] + 7] = [0, 0, 1, 1, 0, 0, 0]
    d.qvel[j.dofadr[0]:j.dofadr[0] + 6] = 0


class Drag:
    """Air on the ball's center (drag, Magnus lift: plant/hit.py air) as an applied force, plus
    `push`; the ids and the coefficients looked up once (a name lookup per servo step cost more
    than the drag itself)."""

    def __init__(self, m: mujoco.MjModel, ball: Ball):
        j = m.joint("ball")
        self.dof, self.adr, self.body = int(j.dofadr[0]), int(j.qposadr[0]), int(m.body("ball").id)
        self.k = 0.5 * AIR * ball.cd * math.pi * ball.radius ** 2
        self.km = 0.5 * AIR * math.pi * ball.radius ** 3
        self.f, self.zero = np.zeros(3), np.zeros(3)

    def __call__(self, d: mujoco.MjData, push=None) -> np.ndarray:
        air(d.qpos, d.qvel, self.dof, self.adr, self.k, self.km, self.zero if push is None else push, self.f)
        d.xfrc_applied[self.body, :3] = self.f
        return self.f


def pivot(plant) -> np.ndarray:
    """The point (plate frame, mm) a tilt turns about: (1+k)·r above the plate top."""
    b = plant.ball
    return np.array([0.0, 0.0, plant.plate_top + (1 + b.k) * b.radius_mm])
