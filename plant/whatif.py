"""What-ifs on a Plant as built (at rest at pose 0): quantities the real machine's host does not know of."""

from __future__ import annotations

import mujoco

from plant import stepper as stp
from plant.kernel import DEAD, TD, pack
from hw.params import drive
from hwc.motor.emu.servo import at_j0, load


def set_j0(plant, j0: float) -> None:
    """The rotor inertia (kg·m²) of every drive: the servo's cascade is in α units (its ceilings rescale, its
    gains do not: hwc/motor/emu/servo.py at_j0), the torque J0·α the drive applies, and the armature at the crank
    follow, in the Python step and in the kernel (Stepper.G, read once at construction) alike."""
    plant.flush()  # MuJoCo at the clock before the model changes (plant/macro.py)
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
    plant.bank.F[:, DEAD] += plant.bank.F[:, TD] * (
        td - 1.0
    )  # a clocked drive's F5 waits DEAD (td less the bench's), set once with the bank
    plant.bank.F[:, TD] *= td


def set_sway(plant, side: float = 1.0, tilt: float = 1.0, ring: float = 1.0) -> None:
    """The springs the plate stands on (plant/sway.py): sideways and tilt stiffness, each x the measured, and the damping of all x `ring`."""
    if plant.give is None:
        raise ValueError("set_sway: a rigid machine (give=None) has no springs")
    plant.flush()
    g, m = plant.give, plant.m
    for kind, k, c in (("slide", g.side * side, g.side_c), ("hinge", g.tilt * tilt, g.tilt_c)):
        for axis in "xy":
            j = m.joint(f"foot_{kind}_{axis}")
            m.jnt_stiffness[j.id], m.dof_damping[j.dofadr[0]] = k, c * ring
    plant._forward()
