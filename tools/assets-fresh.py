"""tools/assets-fresh.py [assets-dir]: are web/assets (default: this checkout's) built from this checkout's inputs?

One line on stdout: `fresh`, `stale` (a recorded input or term differs now, named with the command that remakes it) or
`unknown` (no build record: made before source/provenance.py, or never built). Exit 0 fresh, 1 stale, 2 unknown.

The record is source/provenance.py's (web/assets/provenance.json, written by each producer): the build's STEPs, plate design,
materials and hardware, and each product's inputs and terms. Its rule is kept: a code change under a producer is not
staleness (an output-neutral edit must not throw away an hour of build), it is only noted. uv.lock is not part of the record:
twin/build.py (a closure root) records its own inputs, and this tool does not invent a second record beside it.

A pair check sits beside the freshness: rig.json and stewart.xml must close together. Built from different builds (a mixed pair:
felix's rig with this checkout's stewart.xml) each closes alone, but not together. At the zero pose, with the cranks from the IK and
every passive joint at its layout (host/dynamics.py: every loop closes at pose 0), a matched pair's mounts meet their sockets to
~0; the check allows TOL_MM. Nothing is closed by a solver: a solver would absorb a few mm and hide the mismatch.

felix-run (tools/felix-run.sh assets_) ships this checkout's assets to felix only when this says fresh; where.sh shows it.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from source import provenance  # noqa: E402  (the repo root is put on the path above)

TOL_MM = 0.01  # a mount misses its socket at the zero pose by more than this: the pair is mixed (a matched pair: ~0; a mixed one 1.2–9.5 mm)


def pair_gap(assets: Path) -> float:
    """The largest mount-to-socket gap (mm) of any leg at the zero pose, the cranks from the IK and each passive joint at its
    layout (host/dynamics.py's own model of the loops): a Dynamics built on rig.json and stewart.xml, read, not closed."""
    import mujoco  # noqa: PLC0415 — the model's own libraries, loaded only for the pair check
    import numpy as np  # noqa: PLC0415

    from balance.kin import pose_rotation  # noqa: PLC0415
    from host.dynamics import Dynamics  # noqa: PLC0415

    rig = json.loads((assets / "rig.json").read_text())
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
    r, _ = dyn._loops()  # noqa: SLF001 — the model's own loop residual (host/dynamics.py _loops), read here, not closed
    return float(np.linalg.norm(r.reshape(-1, 6)[:, :3], axis=1).max() * 1e3)


def pair_fault(assets: Path) -> str | None:
    """None when rig.json and stewart.xml close together at the zero pose; else the reason (a mixed pair, or a pair that does not load)."""
    try:
        gap = pair_gap(assets)
    except Exception as e:  # noqa: BLE001 — a pair that does not load as one model is not a pair
        return f"rig.json and stewart.xml do not load as one model ({type(e).__name__}: {e}); run `npm run build`"
    if gap > TOL_MM:
        return (f"rig.json and stewart.xml are a mixed pair: at the zero pose a mount misses its socket by {gap:.3f} mm "
                f"(tolerance {TOL_MM} mm); run `npm run build`")
    return None


def verdict(assets: Path) -> tuple[int, str]:
    """(exit code, the one line) for the assets in `assets`, judged by the record beside them."""
    if not assets.is_dir():
        return 2, f"unknown: {assets} does not exist (npm run assets builds it)"
    record = assets / "provenance.json"
    doc = provenance.read(record)
    if "build" not in doc:
        return 2, (f"unknown: no build record in {assets.name}/provenance.json (made before source/provenance.py, "
                   f"or never built): run `npm run assets`")
    changed, notes = [], []
    for product, entry in sorted(doc.items()):
        terms = None
        if product in provenance.TERMS:
            mod, fn = provenance.TERMS[product].split(":")
            terms = getattr(importlib.import_module(mod), fn)()
        why = provenance.stale(product, None, terms, record)
        if why:
            changed.append(f"{product} ({', '.join(why)}; run `{entry['rerun']}`)")
        elif provenance.code(entry["roots"]) != entry["code"]:
            notes.append(product)
    if (assets / "rig.json").is_file() and (assets / "stewart.xml").is_file():
        if (why := pair_fault(assets)) is not None:
            changed.append(f"pair ({why})")
    if changed:
        return 1, "stale: " + "; ".join(changed)
    note = f" (code changed since the build, not stale: {', '.join(notes)})" if notes else ""
    return 0, f"fresh: built at {doc['build']['commit']}{note}"


def main(argv: list[str]) -> int:
    code, line = verdict(Path(argv[1]) if len(argv) > 1 else ROOT / "web" / "assets")
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
