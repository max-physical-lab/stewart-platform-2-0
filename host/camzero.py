"""calrun.zero.apply{source: camera} (P1.14c): a crank zero taken from the camera's own reading, written by host.server alone.

The reading is one frame of the board with the machine still: per leg, what the board says the crank truly is (ident/boardhome's LegRead,
handed in by its caller: visualhome or skipwatch). It is taken only when the camera can settle it: every requested leg read, finite, on its
branch (not folded, not slipped, not ambiguous), its 1σ within SD_MAX, the legs at rest since the still, and a board model in the store that is
not a twin. The write is calwrites.zero_apply(source="camera"), the one re-zero (host/rezero.py); camd never touches the calibration file.

No camera code is imported here (the real path loads neither mujoco nor the vision stack: tests/test_real_no_sim_imports.py).
"""

from __future__ import annotations

import math

import numpy as np

from host import calib as _calib
from host import calwrites
from host.calstore import CalStore
from host.refused import Refused
from host.rezero import STILL
from host.rigmap import to_target
from host.rigverbs import legs_of

SD_MAX = math.radians(1.0 / 3.0)  # rad: a read's 1σ may be at most a third of a degree, so 3σ stays inside the 1° the branch test takes


def _read_for(reads, leg: int) -> dict:
    r = reads.get(leg) if isinstance(reads, dict) else None
    if r is None:
        raise Refused(f"zero.apply source camera: no camera reading for leg {leg}")
    return r


def _check_read(leg: int, r: dict) -> float:
    """The leg's true crank angle (rad) if the camera settles it; Refused with the reason if not."""
    truth, q, sd = (float(r.get(k, math.nan)) for k in ("truth", "q", "sd"))
    if not (math.isfinite(truth) and math.isfinite(q)):
        raise Refused(f"leg {leg}: the camera's truth and reading must be finite")
    if r.get("slipped"):
        raise Refused(f"leg {leg}: slipped (the crank moved against its motor): the camera cannot give its zero; a person sets it")
    if r.get("folded"):
        raise Refused(f"leg {leg}: folded past its toggle: a fine read is needed, the camera's branch is not taken from a coarse one")
    if r.get("ambiguous"):
        raise Refused(f"leg {leg}: both branches explain the reading: confirm the leg by eye, then re-read")
    if not (math.isfinite(sd) and sd <= SD_MAX):
        raise Refused(f"leg {leg}: sd {math.degrees(sd):.3f}° is not within {math.degrees(SD_MAX):.3f}°: take the reading again")
    return truth


def _board_model_ok() -> bool:
    model = (CalStore(_calib.default_path()).read().get("board") or {}).get("model")
    return isinstance(model, dict) and not model.get("twin_suspect")


def apply(eng, msg: dict) -> str:
    """Refused unless the camera's reading settles every requested leg (see the module doc); then calwrites.zero_apply(source="camera")."""
    legs = sorted(legs_of(msg["legs"]))
    reads = msg.get("reading")
    truths = {leg: _check_read(leg, _read_for(reads, leg)) for leg in legs}
    st = eng.m.status()
    q_now = np.asarray(st.q, float) + np.asarray(eng.s.calib.zero_error, float)
    for leg in legs:
        moved = abs(float(st.q[leg]) - float(_read_for(reads, leg)["q"]))
        if moved >= STILL:
            raise Refused(f"leg {leg} moved {math.degrees(moved):.3f}° since the camera's still: not at rest (STILL {math.degrees(STILL):.3f}°)")
    if not _board_model_ok():
        raise Refused("no usable board model in the store (missing, or a twin): run calrun.fit baseline first")
    truth_q = q_now.copy()
    for leg, t in truths.items():
        truth_q[leg] = t
    truth_theta = [float(x) for x in to_target("crank", np.degrees(truth_q))]  # calwrites.zero_apply takes θ (deg), as the page does
    return calwrites.zero_apply(eng, legs, truth_theta, int(msg["expect_rev"]), bool(msg.get("keep_fraction") is True), source="camera")
