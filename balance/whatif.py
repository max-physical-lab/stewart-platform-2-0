"""What-ifs on a Plant as built (at rest at pose 0): quantities the real machine's host does not know of."""

from __future__ import annotations

import mujoco

from . import stepper as stp
from .kernel import TD, pack
from .params import drive
from .servo import at_j0, load


def set_j0(plant, j0: float) -> None:
    """The rotor inertia (kg·m²) of every drive: the servo's cascade is in α units (its ceilings rescale, its
    gains do not: balance/servo.py at_j0), the torque J0·α the drive applies, and the armature at the crank
    follow, in the Python step and in the kernel (Stepper.G, read once at construction) alike."""
    plant.flush()  # MuJoCo at the clock before the model changes (balance/macro.py)
    plant.j0 = j0
    plant.servo_p.update(at_j0(plant.servo_p, load()[1], j0))  # in place: the drives hold it
    if plant.bank is not None:
        plant.bank.P = pack(plant.servo_p)
    plant.drive = drive(plant.rig, j0)
    plant.m.dof_armature[plant.a_dof] = plant.drive["inertia"]
    mujoco.mj_setConst(plant.m, mujoco.MjData(plant.m))  # the constraints' softness follows the new armature
    if plant._stepper is not None:
        plant._stepper.G[[stp.RATIO, stp.J0, stp.EFF]] = plant.drive["ratio"], j0, plant.drive["efficiency"]
    plant._forward()


def set_servo(plant, kp: float = 1.0, kv: float = 1.0, td: float = 1.0) -> None:
    """The servo's position and speed gains and its delay, each × the fitted value, in every drive (the kernel reads
    them from `bank.P` and `bank.F` each step)."""
    if plant.bank is None:
        raise ValueError("set_servo: the drives as arrays only (Plant(fast=True))")
    plant.flush()
    plant.servo_p.update(kp=plant.servo_p["kp"] * kp, kv=plant.servo_p["kv"] * kv)
    plant.bank.P = pack(plant.servo_p)
    plant.bank.F[:, TD] *= td


def set_torque(plant, k: float) -> None:
    """Every drive's torque and power ceilings × k (a stronger motor, the same rotor and gains): its saturation moved,
    nothing else (the kernel reads them from `bank.P`)."""
    if plant.bank is None:
        raise ValueError("set_torque: the drives as arrays only (Plant(fast=True))")
    plant.flush()
    p = plant.servo_p
    p.update(amax=p["amax"] * k, pacc=p["pacc"] * k, pbrk=p["pbrk"] * k)
    if "dq" in p:
        dw, acc, brk = p["dq"]
        p["dq"] = (dw, [a * k for a in acc], [b * k for b in brk])
    plant.bank.P = pack(p)
