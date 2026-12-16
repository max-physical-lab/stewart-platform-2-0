"""The pair check of the built assets: rig JSON and stewart XML must close together. It loads MuJoCo and the host's dynamics, so it lives
above both and runs as its own command after the leaf judge (source/assetsfresh.py, which must not load them):

    uv run python -m host.tools.assetspair   # 0 fresh and paired | 1 stale or mixed: a line on stderr per refusal | 2 a crash

felix-run asks it before shipping a checkout's assets; the deploy and the harvest ask only the leaf judge. Built from different builds
(a mixed pair: felix's rig with this checkout's stewart XML) each closes alone, but not together. At the zero pose, with the cranks from
the IK and every passive joint at its layout (host/rules/dynamics.py: every loop closes at pose 0), a matched pair's mounts meet their sockets
to ~0; the check allows TOL_MM. Nothing is closed by a solver: a solver would absorb a few mm and hide the mismatch.
"""

from __future__ import annotations

import sys
from pathlib import Path

from core import paths
from core.rig import rig_of
from source import assetsfresh

TOL_MM = 0.01  # a mount misses its socket at the zero pose by more than this: the pair is mixed (a matched pair: ~0; a mixed one 1.2–9.5 mm)


def pair_gap(assets: Path) -> float:
    """The largest mount-to-socket gap (mm) of any leg at the zero pose, the cranks from the IK and each passive joint at its
    layout (host/rules/dynamics.py's own model of the loops): a Dynamics built on rig JSON and stewart XML, read, not closed."""
    import mujoco  # the model's own libraries, loaded only for the pair check
    import numpy as np

    from host.rules.dynamics import Dynamics  # lazy: defers coal/mujoco/numba/scipy
    from kin.crank import pose_rotation  # lazy: defers numba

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
    d.qpos[dyn.plate_q : dyn.plate_q + 7] = [*(dyn.center + pose[:3] * 1e-3), *quat]
    d.qpos[dyn.passive_adr] = dyn.home
    r, _ = dyn._loops()  # the model's own loop residual (host/rules/dynamics.py _loops), read here, not closed
    return float(np.linalg.norm(r.reshape(-1, 6)[:, :3], axis=1).max() * 1e3)


def pair_fault(assets: Path) -> str | None:
    """None when rig JSON and stewart XML close together at the zero pose; else the reason (a mixed pair, or a pair that does not load)."""
    try:
        gap = pair_gap(assets)
    except Exception as e:  # noqa: BLE001 a pair that does not load as one model is not a pair
        return f"rig.json and stewart.xml do not load as one model ({type(e).__name__}: {e}); run `npm run build`"
    if gap > TOL_MM:
        return (
            f"rig.json and stewart.xml are a mixed pair: at the zero pose a mount misses its socket by {gap:.3f} mm "
            f"(tolerance {TOL_MM} mm); run `npm run build`"
        )
    return None


def refusals(assets: Path | None = None) -> list[str]:
    """The leaf judge's refusals, then the pair's fault (only when the assets hold a pair to judge). `assets`: judge that directory
    instead of this checkout's built assets (tools/assets-pull.sh judges a peer's copy this way)."""
    if assets is None:
        out = assetsfresh.refusals()
        assets = paths.ASSETS
    else:
        assets = Path(assets)
        out = assetsfresh.refusals(assets)
    if (
        (assets / "rig.json").is_file()
        and (assets / "stewart.xml").is_file()
        and (fault := pair_fault(assets)) is not None
    ):
        out.append(f"stale assets (check: pair, host/tools/assetspair.py): {fault}")
    return out


def main(argv: list[str] | None = None) -> int:
    """`[]`: judge this checkout's built assets; `[DIR]`: judge the directory DIR (the same two checks, the same refusals);
    `--repairable DIR`: 0 also when what is refused has a remedy without a build (source/assetsfresh.py beyond_repair; a mixed pair has none)."""
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["--repairable"]:
        return assetsfresh.run(
            lambda: assetsfresh.beyond_repair(refusals(Path(args[1]))), "fresh, or one repair from it (pair checked)"
        )
    assets = Path(args[0]) if args else None
    return assetsfresh.run(lambda: refusals(assets), "fresh (pair checked)")


if __name__ == "__main__":
    sys.exit(main())
