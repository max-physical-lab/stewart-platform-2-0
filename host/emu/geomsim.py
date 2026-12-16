"""The identified legs the simulated machine is built on, read from the calibration store: the accepted fit REAL applies (host/rules/applied.py
`geom`). The emulator (host/emu/emulator.py: the plant's links, plant/identified.py) and the SIM hub's host (host/served/realsession.py,
host/served/simcam.py: the IK it drives) read the same store, so they cannot disagree with REAL on the mechanism. No export step and no cache:
a new accepted fit reaches SIM at its next start (#919). No accepted fit: the simulated machine is CAD's.

    uv run python -m host.tools.calcli [--path P] [--rig R] show     the identified legs the store gives, or that there are none (CAD)

A store fitted against another rig geometry (or with no geometry stamp) is refused: the identification is for that CAD, not this one.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from core import paths
from host.emu import geomread
from host.link import calgeom
from kin import lash as LA
from kin import mech as MK


def load(rig: dict, store: Path | None = None) -> dict | None:
    """{"legs": the identified legs (66, kin/mech.py), "lash": each drive's backlash (6, rad) or None, "source": {"store", "rev", "at"}} of the
    calibration store at `store` (default: paths.calibration_path()); None if it holds no accepted identification (CAD). ValueError if the store
    was fitted for another rig geometry, has no geometry stamp, or its backlash is another band or negative."""
    src = Path(store) if store is not None else paths.calibration_path()
    if not src.exists():
        return None
    doc = json.loads(src.read_text(encoding="utf-8"))
    if not geomread.accepted(doc):
        return None
    stamp = doc.get("geom")
    if not isinstance(stamp, dict):
        raise ValueError(f"{src}: no geometry stamp, so the fit is not known to be for this rig (calcli restamp)")
    diff = calgeom.geom_diff(stamp, calgeom.geom_of(rig))
    if diff:
        raise ValueError(
            f"{src}: fitted for another rig.json geometry ({'; '.join(diff)}): refit, or restamp if the numbers are checked"
        )
    lash = geomread.lash(doc)
    if lash is not None and not np.all(lash >= 0):
        raise ValueError(f"{src}: a negative backlash (kin/lash.py offsets assume beta >= 0): refit")
    return {
        "legs": geomread.legs(doc),
        "lash": lash,
        "source": {"store": str(src), "rev": doc.get("rev"), "at": doc[geomread.FIT].get("at")},
    }


def load_or_refuse(rig: dict, store: Path | None = None) -> dict | None:
    """`load`, with the refusal said as what to do: the emulator and the SIM hub both start from this (a refused store stops the start, it is not CAD)."""
    try:
        return load(rig, store)
    except ValueError as e:
        raise ValueError(
            f"the identified legs refused, so the simulated machine will not start: {e}. Fix the store (uv run python -m host.tools.calcli status), "
            "or run CAD (--geometry cad)"
        ) from e


def sections(ident: dict) -> dict:
    """The identification as the store's sections (host/emu/geomread.py `legs`, `names`) for a host to apply (host/rules/applied.py `geom`)."""
    mech = {"legs": np.asarray(ident["legs"], float).tolist(), "names": list(MK.NAMES)}
    if ident.get("lash") is not None:
        mech |= {"lash": np.asarray(ident["lash"], float).tolist(), "lash_band": LA.BAND}
    return {
        geomread.MECH: mech,
        geomread.FIT: {
            "at": ident["source"].get("at"),
            "recs": [],
            "held_out": {},
            "cad": {},
            "file": ident["source"]["store"],
        },
    }
