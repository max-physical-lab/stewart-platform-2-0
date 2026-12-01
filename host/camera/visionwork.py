"""The skip monitor's judge, in a child process of its own (06 P3.7a): one still's crank errors against the vision model the calibration
store holds: its accepted geometric identification (host/cal/geomjudge.py GeomModel, 12-01), else the board model the baseline fit wrote
(host/cal/skipwatch.py Model). `model_kind` says which.

Only this child imports the models (mujoco, cv2, scipy, and the identified legs' kernels); the server takes numbers back through host/worker.py, never the model. The
model is built once per store content (the hash of the sections it is made from), so a still costs one crank-error solve, not a rebuild.

    w = Worker("host.camera.visionwork:VisionWork", rig, qos=BACKGROUND)
    w.call("judge", store_path, still).result()   -> {e_deg, rms_px, corners, bad, q_rad, mono}
    w.call("warm", store_path)                    the model built ahead of the first still (host/camera/visioncal.py: at the hub's start)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from host.cal import geomstore as GS
from host.cal.calstore import CalStore
from host.cal.skiprule import LIMIT, TRUST_PX

if TYPE_CHECKING:
    from host.cal.geomjudge import GeomModel
    from host.cal.skipwatch import Model  # (mujoco and numba: imported here, in the child, only)


def model_kind(doc: dict) -> str | None:
    """Which model judges a still: "geom" (the store's accepted geometric identification, host/cal/geomjudge.py), else "board" (the
    vision fit's board.model, host/cal/skipwatch.py Model), else None (none installed)."""
    if GS.accepted(doc):
        return "geom"
    return "board" if isinstance(doc.get("board", {}).get("model"), dict) else None


class VisionWork:
    def __init__(self, rig: dict):
        self.rig = rig  # (the rig's dict: the worker's args are pickled to the child)
        self._key: str | None = None
        self._model: Model | GeomModel | None = None
        self.kind: str | None = None  # the model's kind (model_kind) the judge uses now

    def _model_of(self, store_path: str) -> Model | GeomModel:
        doc = CalStore(Path(store_path)).read()
        kind = model_kind(doc)
        if kind is None:
            raise ValueError("no vision model in the calibration store (neither an accepted geometric identification nor board.model)")
        held = {k: doc.get(k) for k in (GS.SENSE, GS.MECH, GS.FIT)} if kind == "geom" else doc.get("board", {}).get("model")
        key = hashlib.sha256(json.dumps([kind, held], sort_keys=True, default=str).encode()).hexdigest()
        if key != self._key or self._model is None:  # a new model (a fit, a baseline run, a restore): rebuilt once
            if kind == "geom":
                from host.cal.geomjudge import GeomModel as _Geom  # (cv2, scipy: in the child only)
                self._model = _Geom.from_store(doc, self.rig)
            else:
                from host.cal.skipwatch import Model as _Model  # mujoco and numba: loaded here, in the child only
                self._model = _Model.from_store(doc, self.rig)
            self._key, self.kind = key, kind
        return self._model

    def warm(self, call, store_path: str) -> bool:
        """The board model built now (the first judge then costs a solve, not a build); False: the store has no board model."""
        if model_kind(CalStore(Path(store_path)).read()) is None:
            return False
        self._model_of(store_path)
        return True

    def judge(self, call, store_path: str, still: dict) -> dict:
        """One still (`q` rad (6,), `ids`, `px` (k, 2) raw pixels, `mono` s) -> its crank errors (deg, true − read) and its verdict's inputs.
        A still whose rms is above TRUST_PX is not judged: `bad` stays empty (ident/skiprule.Judgement)."""
        model = self._model_of(store_path)
        q = np.asarray(still["q"], float)
        ids = np.asarray(still["ids"], int)
        px = np.asarray(still["px"], float).reshape(-1, 2)
        e, rms = model.crank_error(q, ids, px)
        bad = [i for i in range(6) if abs(e[i]) >= LIMIT] if rms <= TRUST_PX else []
        return {"e_deg": e.tolist(), "rms_px": rms, "corners": int(len(ids)), "bad": bad, "q_rad": q.tolist(), "mono": float(still["mono"])}
