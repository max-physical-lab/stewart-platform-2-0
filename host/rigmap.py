"""The one rig map (P1.14b2): what a target means in the machine's crank angles, and its inverse. Callers use `to_crank` and `to_target`
only; the crank-level rig's map is data (host/rigdata.py MAP_SIGN, MAP_OFFSET), the platform's is the IK (balance/kin.py CrankIK).

    to_crank("crank", theta_deg)     the crank angles q (deg, six) of the bench's theta (deg, six): q = MAP_SIGN·θ + MAP_OFFSET
    to_target("crank", q_deg)        its inverse: θ = MAP_SIGN·(q − MAP_OFFSET)
    to_crank("platform", pose, ik=, q0=)   the platform's pose through the IK (degrees; q0: the crank angles to start from, rad)
    to_target("platform", q_rad, ik=, guess=)   the pose the crank angles close on (forward kinematics)
"""

from __future__ import annotations

import numpy as np

from host.rigdata import MAP_OFFSET, MAP_SIGN

_SIGN = np.asarray(MAP_SIGN, float)
_OFFSET = np.asarray(MAP_OFFSET, float)


def to_crank(rig: str, target, *, ik=None, q0=None) -> np.ndarray:
    """The crank angles (deg, six) that `target` means on `rig`: a theta vector ("crank") or a pose ("platform", through `ik`)."""
    if rig == "crank":
        return _SIGN * np.asarray(target, float) + _OFFSET
    if rig == "platform":
        if ik is None:
            raise ValueError("to_crank('platform') needs the host's IK")
        q, ok = ik.reach(np.asarray(target, float), np.zeros(6) if q0 is None else np.asarray(q0, float))
        if not np.all(ok):
            raise ValueError("to_crank('platform'): the pose is out of reach")
        return np.degrees(q)
    raise ValueError(f"rig {rig!r}: 'crank' or 'platform'")


def to_target(rig: str, q, *, ik=None, guess=None) -> np.ndarray:
    """The inverse of `to_crank`: the theta (deg) of crank angles q (deg) on the crank-level rig, or the pose they close on (platform: `q` rad)."""
    if rig == "crank":
        return _SIGN * (np.asarray(q, float) - _OFFSET)
    if rig == "platform":
        if ik is None:
            raise ValueError("to_target('platform') needs the host's IK")
        return np.asarray(ik.forward(np.asarray(q, float), guess), float)
    raise ValueError(f"rig {rig!r}: 'crank' or 'platform'")
