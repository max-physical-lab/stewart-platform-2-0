"""The pair check of the built assets: rig.json and stewart.xml must close together. source/assetsfresh.py asks it only when asked
(`--with-pair`, or refusals(pair=True)): it loads MuJoCo and the dynamics, which the leaf judge must not. Built from different builds
(a mixed pair: felix's rig with this checkout's stewart.xml) each closes alone, but not together. At the zero pose, with the cranks from
the IK and every passive joint at its layout (host/dynamics.py: every loop closes at pose 0), a matched pair's mounts meet their sockets
to ~0; the check allows TOL_MM. Nothing is closed by a solver: a solver would absorb a few mm and hide the mismatch.
"""

from __future__ import annotations

from pathlib import Path

from core.rig import rig_of

TOL_MM = 0.01  # a mount misses its socket at the zero pose by more than this: the pair is mixed (a matched pair: ~0; a mixed one 1.2–9.5 mm)


def pair_gap(assets: Path) -> float:
    """The largest mount-to-socket gap (mm) of any leg at the zero pose, the cranks from the IK and each passive joint at its
    layout (host/dynamics.py's own model of the loops): a Dynamics built on rig.json and stewart.xml, read, not closed."""
    import mujoco  # the model's own libraries, loaded only for the pair check
    import numpy as np

    from host.dynamics import Dynamics
    from kin.crank import pose_rotation

    rig = rig_of(assets)
    dyn = Dynamics(rig, assets / "stewart.xml")
    pose = np.zeros(6)
    q, ok = dyn.ik.reach(pose)
    if not ok.all():
        raise RuntimeError(f"rig.json's IK cannot reach the zero pose (legs {np.where(~ok)[0].tolist()})")
    d = dyn.d
    d.qpos[:] = 0
    d.qpos[dyn.crank_adr] = q
    quat = np.zeros(4)
    mujoco.mju_mat2Quat(quat, pose_rotation(*pose[3:]).ravel())
    d.qpos[dyn.plate_q:dyn.plate_q + 7] = [*(dyn.center + pose[:3] * 1e-3), *quat]
    d.qpos[dyn.passive_adr] = dyn.home
    r, _ = dyn._loops()  # the model's own loop residual (host/dynamics.py _loops), read here, not closed
    return float(np.linalg.norm(r.reshape(-1, 6)[:, :3], axis=1).max() * 1e3)


def pair_fault(assets: Path) -> str | None:
    """None when rig.json and stewart.xml close together at the zero pose; else the reason (a mixed pair, or a pair that does not load)."""
    try:
        gap = pair_gap(assets)
    except Exception as e:  # noqa: BLE001 a pair that does not load as one model is not a pair
        return f"rig.json and stewart.xml do not load as one model ({type(e).__name__}: {e}); run `npm run build`"
    if gap > TOL_MM:
        return (f"rig.json and stewart.xml are a mixed pair: at the zero pose a mount misses its socket by {gap:.3f} mm "
                f"(tolerance {TOL_MM} mm); run `npm run build`")
    return None
