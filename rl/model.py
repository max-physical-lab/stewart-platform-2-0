"""The RL physics: the plate on six pose joints following the drive's trajectory, and the ball.

Contact-reduced on purpose. In Balance the ball touches only the plate (an episode ends when it leaves), and
the action region is certified clear of every proxy contact (rl/region.py), so the legs enter only through
the plate's motion, which the drive model (rl/cascade.py: the SERVO42D cascade on each crank, the cranks
coupled through the machine's inertia, fitted and validated on the full machine by rl/fit.py) produces and
rl/drivekern.py streams in as each substep's inputs. Per pose DOF (slide x, y, z, then hinge yaw, pitch, roll
at the pose origin: R = Rz·Ry·Rx = pose_rotation) a joint with armature M (the pose-space inertia at the
base), a stiff position actuator (kp = M·ω_t², kv = 2M·ω_t: the tracker) and a motor (the feedforward force
M·ẍ). The ball's reaction on the plate (46 g on ~5 kg of reflected inertia) is not fed back to the drive.

The plate's collider is the full model's (cylinder, rl/fit.py `plate`); the ball is balance/ball.py
add_ball's (its contact solref, solimp, condim 6, the elliptic cone, friction), unparked. Air: MuJoCo's
ellipsoid fluid model with the blunt-drag coefficient = Cd (½ρ·Cd·A·|v|·v, ball.py's drag) and no viscosity;
the Magnus term of the ellipsoid model stands in for ball.py's.
Units: MuJoCo's (m, rad); ctrl = [tracker targets (SI), feedforward forces (N, N·m)] in joint order.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import mujoco
import numpy as np

from balance.ball import AIR, BALLS, Ball, add_ball, unpark

from .drivekern import OMEGA_T

MM = 1e-3
SUBSTEPS = 2  # MuJoCo steps per host tick (800 Hz → 6.25e-4 s); 3 with implicitfast fits the full machine no better (rl.fidelity A/B)
JOINTS = (("x", 0, [1, 0, 0]), ("y", 1, [0, 1, 0]), ("z", 2, [0, 0, 1]),  # (name, pose index, axis)
          ("yaw", 5, [0, 0, 1]), ("pitch", 4, [0, 1, 0]), ("roll", 3, [1, 0, 0]))
POSE_OF_JOINT = np.array([j[1] for j in JOINTS])  # ctrl[i] = pose[POSE_OF_JOINT[i]] (SI)
SI = np.array([MM, MM, MM, np.pi / 180, np.pi / 180, np.pi / 180])  # pose units -> SI, pose order


@dataclass(frozen=True)
class Draw:
    """One model variant's ball off the nominal (domain randomization: rl/dr.py; the drive's draws are per env
    arrays, rl/dr.py `drive`)."""
    ball_mass: float = 1.0
    ball_k: float = 1.0  # × the ball's inertia ratio k
    mu: float = 1.0  # × the impact's sliding friction μ (balance/impact.py: a touchdown's tangential impulse cap)
    mu_s: float = 1.0  # × static friction (MuJoCo's contact friction: rolling, resting; ball.py mu_s)
    ex: float = 0.0  # + tangential restitution e_x of a gripping impact (balance/impact.py; clipped at 0)
    roll: float = 1.0  # × rolling resistance
    cd: float = 1.0  # × drag
    restitution: float = 1.0  # × e
    spin: float = 1.0  # × torsional friction


def ball_of(law: dict, draw: Draw = Draw()) -> Ball:
    b = BALLS[law["ball"]]
    return replace(b, mass=b.mass * draw.ball_mass, k=b.k * draw.ball_k, mu=b.mu * draw.mu, mu_s=b.mu_s * draw.mu_s,
                   ex=b.ex + min(max(draw.ex, -b.ex), b.ex),  # symmetric about the ball's e_x and ≥ 0 (ping-pong's 0: not drawn)
                   roll=b.roll * draw.roll, cd=b.cd * draw.cd, restitution=min(0.99, b.restitution * draw.restitution), spin=b.spin * draw.spin)


def build(law: dict, draw: Draw = Draw(), substeps: int = SUBSTEPS, euler: bool = True, air: bool = True) -> mujoco.MjModel:
    """`substeps` MuJoCo steps per host tick; `euler`: MuJoCo's semi-implicit Euler (else implicitfast: ~1 µs a step dearer, no closer to the full machine);
    `air` False: no fluid model (the Catch step applies balance/hit.py's air, the plant's: rl/catchphys.py)."""
    spec = mujoco.MjSpec()
    o = spec.option
    o.timestep = 1.0 / (law["rate"] * substeps)
    o.cone = mujoco.mjtCone.mjCONE_ELLIPTIC
    o.integrator = mujoco.mjtIntegrator.mjINT_EULER if euler else mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    o.density, o.viscosity = (AIR if air else 0.0), 0.0
    pl = law["plate"]
    plate = spec.worldbody.add_body(name="plate", pos=[c * MM for c in pl["center"]])
    plate.gravcomp = 1  # the drives hold its weight (their sag: 0.03 mm, host/dynamics.py sag)
    M = np.array(law["inertia"])  # pose order
    for name, k, axis in JOINTS:
        kind = mujoco.mjtJoint.mjJNT_SLIDE if k < 3 else mujoco.mjtJoint.mjJNT_HINGE
        plate.add_joint(name=name, type=kind, axis=axis, armature=float(M[k]))
    plate.add_geom(name="plate", type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[pl["radius"] * MM, pl["half"] * MM, 0],
                   pos=[0, 0, pl["z"] * MM], mass=1e-6)  # its mass and inertia are in the armature
    for name, k, _ in JOINTS:
        a = spec.add_actuator(name=name, target=name, trntype=mujoco.mjtTrn.mjTRN_JOINT)
        a.set_to_position(kp=float(M[k] * OMEGA_T ** 2), kv=float(2 * OMEGA_T * M[k]))
    for name, _, _ in JOINTS:
        spec.add_actuator(name=name + "_ff", target=name, trntype=mujoco.mjtTrn.mjTRN_JOINT)  # motor, gear 1
    b = ball_of(law, draw)
    add_ball(spec, b)
    if air:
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


def start_state(template: np.ndarray, nq: int, pose: np.ndarray, x0: np.ndarray, v0: np.ndarray, center, lift: float) -> np.ndarray:
    """(k, state) mj state rows (`template`'s layout: time, qpos, qvel, …): the plate at pose (k, 6) (mm, deg), the
    ball on it at plate-frame x0 (k, 2) mm, `lift` mm above the plate frame (roll and pitch: yaw, held at 0 by the
    region, is not applied), moving at v0 (k, 2) mm/s: the plate frame's horizontal block of R·v0 in world x, y (the
    tilt's small vertical part left out)."""
    k = len(pose)
    S = np.tile(template, (k, 1))
    S[:, 1:7] = pose[:, POSE_OF_JOINT] * SI[POSE_OF_JOINT]
    r, p = np.radians(pose[:, 3]), np.radians(pose[:, 4])
    cr, sr, cp, sp = np.cos(r), np.sin(r), np.cos(p), np.sin(p)
    Rm = np.stack([np.stack([cp, sp * sr, sp * cr], -1), np.stack([0 * r, cr, -sr], -1), np.stack([-sp, cp * sr, cp * cr], -1)], 1)
    local = np.c_[x0, np.full(k, lift)]
    world = center + pose[:, :3] + np.einsum("kij,kj->ki", Rm, local)
    qa, da = 1 + 6, 1 + nq + 6  # the ball's free joint after the plate's six
    S[:, qa:qa + 3], S[:, qa + 3:qa + 7] = world * 1e-3, [1.0, 0, 0, 0]
    S[:, da:da + 6] = 0.0
    S[:, da:da + 2] = np.einsum("kij,kj->ki", Rm[:, :2, :2], v0) * 1e-3
    return S
