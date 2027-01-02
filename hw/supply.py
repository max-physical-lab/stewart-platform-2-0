"""This machine's motor supply, the speed cap that follows from it (the drive model: hwc.motor.emu.servo) and its CAN layout."""

# V: the SERVO42D supply (user, 2026-10-19); the bench's, 12–14 V by inference (hwc.motor.emu.motor_dq)
MACHINE_VDC = 24.0
# The machine's motor-speed cap (RPM), its one owner: rpm_cap at MACHINE_VDC (K8's onset scaled with
# the supply, less 5 %; tests/test_rpm_cap.py keeps it equal): the live session's F5 speed field,
# Dynamics.rpm_max's default (host/machine/machine.py, host/rules/plan.py), mech JSON's and the design studies' speed limit
RPM_MAX = 2500.0
BUSES = ((0, 1, 2), (3, 4, 5))  # legs on bus 0 (FDCAN2: drive IDs 1-3) and bus 1 (FDCAN1: IDs 4-6)
