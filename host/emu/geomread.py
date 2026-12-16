"""The geometric identification as the calibration store holds it, read side only: the section keys, the legs' 66 values, each
drive's backlash and whether the store accepted the fit. The machine layer reads these (the simulated machine's geometry,
host/emu/geomsim.py); the writers and the section builders are host/cal/geomstore.py's."""

from __future__ import annotations

import numpy as np

SENSE, MECH, FIT = "sense", "mech", "geomfit"


def legs(doc: dict) -> np.ndarray:
    from kin import (
        mech as MK,
    )  # (kin.crank's numba kernels: not for a reader of `accepted` alone)  # lazy: defers numba

    m = doc.get(MECH)
    if m is None:
        return np.zeros(6 * MK.NL)
    if list(m.get("names", MK.NAMES)) != list(MK.NAMES):
        raise ValueError(f"mech.names {m.get('names')}: this code's are {MK.NAMES}")
    return np.array(m["legs"], float)


def lash(doc: dict) -> np.ndarray | None:
    """Each drive's backlash (rad, 6) as the store has it, None: none. A store fitted with another BAND is refused (refit)."""
    from kin import lash as LA  # lazy: defers numba

    m = doc.get(MECH) or {}
    if m.get("lash") is None:
        return None
    if float(m.get("lash_band", LA.BAND)) != LA.BAND:
        raise ValueError(f"mech.lash_band {m.get('lash_band')}: this code's is {LA.BAND} (refit)")
    return np.array(m["lash"], float)


def accepted(doc: dict) -> bool:
    return bool(doc.get(FIT, {}).get("accepted"))
