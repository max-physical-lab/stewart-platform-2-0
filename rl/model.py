"""The RL physics: the plate on six pose joints driven by the fitted drive response, and the ball.

Contact-reduced on purpose. In Balance the ball touches only the plate (an
episode ends when it leaves), and a commanded path in the certified tilt
family makes no proxy contact (tests/test_through.py
test_commanded_motion_meets_no_proxy), so the legs enter only through the
plate's response to its setpoint, which rl/fit.py measures on the full
machine. Per pose DOF (slide x, y, z, then hinge yaw, pitch, roll at the pose
origin: R = Rz·Ry·Rx = pose_rotation) a joint with armature M (the
pose-space inertia at the base, drives reflected) and a position actuator
kp = M·ω², kv = 2ζω·M: per DOF exactly the fitted second-order response,
and the ball's reaction meets the machine's inertia. The setpoint's delay is
the env's (rl/env.py), so it can be drawn per env.

The plate's collider is the full model's (cylinder, rl/fit.py `plate`); the
ball is balance/ball.py add_ball's (its contact solref, solimp, condim 6,
the elliptic cone, friction), unparked. Air: MuJoCo's ellipsoid fluid model
with the blunt-drag coefficient = Cd (½ρ·Cd·A·|v|·v, ball.py's drag) and no
viscosity; the Magnus term of the ellipsoid model stands in for ball.py's.
Units: MuJoCo's (m, rad); ctrl = the pose in m, rad.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import mujoco
import numpy as np

from balance.ball import AIR, BALLS, Ball, add_ball, unpark

MM = 1e-3
SUBSTEPS = 2  # MuJoCo steps per host tick (800 Hz → 6.25e-4 s); 3 with implicitfast fits the full machine no better (rl.fidelity A/B)
JOINTS = (("x", 0, [1, 0, 0]), ("y", 1, [0, 1, 0]), ("z", 2, [0, 0, 1]),  # (name, pose index, axis)
          ("yaw", 5, [0, 0, 1]), ("pitch", 4, [0, 1, 0]), ("roll", 3, [1, 0, 0]))
POSE_OF_JOINT = np.array([j[1] for j in JOINTS])  # ctrl[i] = pose[POSE_OF_JOINT[i]] (SI)
SI = np.array([MM, MM, MM, np.pi / 180, np.pi / 180, np.pi / 180])  # pose units -> SI, pose order


@dataclass(frozen=True)
class Draw:
    """One env's physics off the law's nominal (domain randomization: rl/dr.py)."""
    omega: float = 1.0  # × every DOF's ω
    zeta: float = 1.0  # × ζ
    inertia: float = 1.0  # × M (plate mass/inertia, J0)
    ball_mass: float = 1.0
    ball_k: float = 1.0  # × the ball's inertia ratio k
    mu: float = 1.0  # × sliding friction
    roll: float = 1.0  # × rolling resistance
    cd: float = 1.0  # × drag
    restitution: float = 1.0  # × e
    spin: float = 1.0  # × torsional friction
    friction: float = 0.0  # N·m of Coulomb friction per crank (joint and belt losses the servo fit does not hold), as each DOF's frictionloss


def ball_of(law: dict, draw: Draw = Draw()) -> Ball:
    b = BALLS[law["ball"]]
    return replace(b, mass=b.mass * draw.ball_mass, k=b.k * draw.ball_k, mu=b.mu * draw.mu, roll=b.roll * draw.roll,
                   cd=b.cd * draw.cd, restitution=min(0.99, b.restitution * draw.restitution), spin=b.spin * draw.spin)


def build(law: dict, draw: Draw = Draw(), substeps: int = SUBSTEPS, euler: bool = True) -> mujoco.MjModel:
    """`substeps` MuJoCo steps per host tick; `euler`: MuJoCo's semi-implicit Euler (else implicitfast: ~1 µs a step dearer, no closer to the full machine)."""
    spec = mujoco.MjSpec()
    o = spec.option
    o.timestep = 1.0 / (law["rate"] * substeps)
    o.cone = mujoco.mjtCone.mjCONE_ELLIPTIC
    o.integrator = mujoco.mjtIntegrator.mjINT_EULER if euler else mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    o.density, o.viscosity = AIR, 0.0
    pl = law["plate"]
    plate = spec.worldbody.add_body(name="plate", pos=[c * MM for c in pl["center"]])
    plate.gravcomp = 1  # the drives hold its weight (their sag: 0.03 mm, host/dynamics.py sag)
    M = np.array(law["inertia"]) * draw.inertia  # pose order
    for name, k, axis in JOINTS:
        kind = mujoco.mjtJoint.mjJNT_SLIDE if k < 3 else mujoco.mjtJoint.mjJNT_HINGE
        fl = draw.friction * law.get("jq_abs_sum", [0.0] * 6)[k]  # crank friction seen along DOF k
        plate.add_joint(name=name, type=kind, axis=axis, armature=float(M[k]), frictionloss=float(fl))
    plate.add_geom(name="plate", type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[pl["radius"] * MM, pl["half"] * MM, 0],
                   pos=[0, 0, pl["z"] * MM], mass=1e-6)  # its mass and inertia are in the armature
    for name, k, _ in JOINTS:
        f = law["dofs"][("x", "y", "z", "roll", "pitch", "yaw")[k]]
        om, ze = f["omega"] * draw.omega, f["zeta"] * draw.zeta
        a = spec.add_actuator(name=name, target=name, trntype=mujoco.mjtTrn.mjTRN_JOINT)
        a.set_to_position(kp=float(M[k] * om ** 2), kv=float(2 * ze * om * M[k]))
    b = ball_of(law, draw)
    add_ball(spec, b)
    g = spec.geom("ball")
    g.fluid_ellipsoid = 1
    g.fluid_coefs = np.array([b.cd, 0.0, 0.0, 0.0, 1.0])  # blunt drag = Cd; slender, angular, Kutta off; Magnus 1
    m = spec.compile()
    unpark(m, b)
    return m


def home_qpos(m: mujoco.MjModel, base) -> np.ndarray:
    """qpos with the plate at pose `base` (mm, deg) and the ball parked 1 m up."""
    q = m.qpos0.copy()
    q[:6] = np.asarray(base, float)[POSE_OF_JOINT] * SI[POSE_OF_JOINT]
    return q
