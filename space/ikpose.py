"""The plate's pose and the mounts' targets as compiled kernels (space/ik.py's
companions): pose -> its transform about the rotation center, each mount's
target, and the error ball's twelve extremes (space/error.py)."""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from .ik import _mm, _mv, rot_into, _wrap, njit

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


@njit()
def pose_T(pose, center, R, t):
    """Poses B×6 (mm, deg) about `center` -> R B×3×3, t B×3 (filled):
    R = Rz(yaw)·Ry(pitch)·Rx(roll), t = center − R·center + xyz."""
    X, Y, Z = np.empty((3, 3)), np.empty((3, 3)), np.empty((3, 3))
    ex, ey, ez = np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), np.array([0, 0, 1.0])
    d = math.pi / 180
    for n in range(pose.shape[0]):
        rot_into(ez, pose[n, 5] * d, Z)
        rot_into(ey, pose[n, 4] * d, Y)
        rot_into(ex, pose[n, 3] * d, X)
        _mm(Z, _mm(Y, X, np.empty((3, 3))), R[n])
        m = _mv(R[n], center)
        for j in range(3):
            t[n, j] = center[j] - m[j] + pose[n, j]


@njit()
def targets(pose, center, MR, Mt, Rp, tp, Rt, tt):
    """The plate's pose transform (Rp B×3×3, tp B×3) and each mount's target
    Tp·M_i (Rt B×6×3×3, tt B×6×3), filled."""
    pose_T(pose, center, Rp, tp)
    for n in range(pose.shape[0]):
        for i in range(6):
            _mm(Rp[n], MR[i], Rt[n, i])
            m = _mv(Rp[n], Mt[i])
            for j in range(3):
                tt[n, i, j] = m[j] + tp[n, j]


@njit()
def extremes(pose, center, e, rho, out):
    """The twelve extremes of the error ball around `pose` (space/error.py) -> out 12×6
    (filled): ±e along x y z, then the turns ±e/ρ about the world axes through
    the rotation center (euler angles kept within 180° of the pose's)."""
    R, t, S, M = np.empty((1, 3, 3)), np.empty((1, 3)), np.empty((3, 3)), np.empty((3, 3))
    pose_T(pose.reshape(1, 6), center, R, t)
    ax, d = np.zeros(3), math.pi / 180
    for n, s in enumerate((1.0, -1.0)):
        for k in range(3):
            o = out[6 * n + k]
            o[:] = pose
            o[k] += s * e
        for k in range(3):
            ax[:] = 0.0
            ax[k] = 1.0
            rot_into(ax, s * e / rho, S)
            _mm(S, R[0], M)
            a = (math.atan2(M[2, 1], M[2, 2]) / d, -math.asin(min(1.0, max(-1.0, M[2, 0]))) / d,
                 math.atan2(M[1, 0], M[0, 0]) / d)
            o = out[6 * n + 3 + k]
            o[:3] = pose[:3]
            for j in range(3):
                o[3 + j] = pose[3 + j] + _wrap((a[j] - pose[3 + j]) * d) / d
