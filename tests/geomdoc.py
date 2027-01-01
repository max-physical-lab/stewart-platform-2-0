"""A calibration store's geometric-identification sections (host/cal/geomstore.py reads them) for the tests that need a store
with an accepted fit: the retired fit wrote them, and nothing in the product writes them now."""

import numpy as np

from host.cal import geomstore as GS
from host.emu.geomread import FIT, MECH, SENSE
from kin import lash as LA
from kin import mech as MK


def sections(vb, p: dict, d, fit: dict, lash=None) -> dict:
    """{sense, mech, geomfit} for a board and its values, with no lens correction left to fold in."""
    assert not np.any(p["lens"]), "the store holds a lens, not a correction to it"
    board = {
        "target": GS.target_json(vb.target),
        "through_cover": bool(vb.through_cover),
        "lens": vb.lens0.to_json(),
        **{k: np.asarray(p[k], float).tolist() for k in ("camera", "map", "place")},
    }
    mech = {"legs": np.asarray(d, float).tolist(), "names": list(MK.NAMES)}
    if lash is not None:
        mech |= {"lash": np.asarray(lash, float).tolist(), "lash_band": LA.BAND}
    return {SENSE: {"board": board}, MECH: mech, FIT: fit}
