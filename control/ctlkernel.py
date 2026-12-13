"""The balancer's tilt as a pose (control/balancer.py): the ball's plate-frame acceleration a tilt gives -> the pose that
turns the plate by it about the pivot, compiled (numba). One map, also read by the crank bound (control/feasible.py)."""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from kin.crankkernel import rpy_matrix
from core.angle import DEG
from core.units import G_MM

fresh(__file__)


@numba.njit(cache=True)
def tilt_pose(ax, ay, k, tilt_max, c, pose):
    """a = (ax, ay) mm/s² (cut to the cap's disk) -> pose = (c − pose_rotation(roll, pitch, 0) @ c, roll, pitch, 0)."""
    n0, n1 = ax * (1 + k) / G_MM, ay * (1 + k) / G_MM
    cap = math.sin(tilt_max * DEG)
    if math.hypot(n0, n1) > cap:
        hn = math.hypot(n0, n1)
        n0, n1 = n0 * cap / hn, n1 * cap / hn
    p = math.asin(n0)
    roll, pitch = math.asin(-n1 / math.cos(p)) / DEG, p / DEG
    # the kernel's one convention; yaw is 0 (the balancer commands no yaw), whose sin and cos are exact (0, 1)
    R00, R01, R02, R10, R11, R12, R20, R21, R22 = rpy_matrix(roll, pitch, 0.0)
    pose[0] = c[0] - (R00 * c[0] + R01 * c[1] + R02 * c[2])
    pose[1] = c[1] - (R10 * c[0] + R11 * c[1] + R12 * c[2])
    pose[2] = c[2] - (R20 * c[0] + R21 * c[1] + R22 * c[2])
    pose[3], pose[4], pose[5] = roll, pitch, 0.0


@numba.njit(cache=True, nogil=True)
def tilt_poses(a, k, tilt_max, c, poses):
    """`tilt_pose` at every row of a (m, 2) into poses (m, 6), the interpreter let go (control/feasible.py's grid)."""
    for i in range(a.shape[0]):
        tilt_pose(a[i, 0], a[i, 1], k, tilt_max, c, poses[i])
