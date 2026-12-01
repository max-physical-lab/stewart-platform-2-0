"""The skip monitor's judge, in a child process of its own: one still's crank errors against the legs the host drives: the
geometric identification the session applies (host/applied.py geom, passed with each still: host/cal/geomjudge.py GeomModel, 12-01), else
the board model the baseline fit wrote in the store (host/cal/skipwatch.py Model). The judge never takes an identification the host does not
drive (one accepted after the session opened is the next session's): its errors are in the host's frame. `model_kind` says what a store holds.

Only this child imports the models (mujoco, cv2, scipy, and the identified legs' kernels); the server takes numbers back through host/worker.py, never the model. The
model is built once per store content (the hash of the sections it is made from), so a still costs one crank-error solve, not a rebuild.

    w = Worker("host.camera.visionwork:VisionWork", rig)
    w.call("judge", store_path, still, geom).result()   -> {e_deg, rms_px, corners, bad, q_rad, mono, plate}   (geom: applied_geom(live);
                                                        plate: the still's pose (mm, deg), None on the board model)
    w.call("warm", store_path, geom)                    the model built ahead of the first still (host/camera/visioncal.py: at the hub's start)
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


def applied_geom(live) -> dict | None:
    """The identification the live session's host drives (host/applied.py geom), None: CAD's (or no session)."""
    return getattr(getattr(getattr(live, "session", None), "applied", None), "geom", None)


class VisionWork:
    def __init__(self, rig: dict):
        self.rig = rig  # (the rig's dict: the worker's args are pickled to the child)
        self._key: str | None = None
        self._model: Model | GeomModel | None = None
        self.kind: str | None = None  # the model's kind (model_kind) the judge uses now

    def _model_of(self, store_path: str, geom: dict | None = None) -> Model | GeomModel:
        doc = CalStore(Path(store_path)).read() if geom is None else {}
        kind = "geom" if geom is not None else "board" if isinstance(doc.get("board", {}).get("model"), dict) else None
        if kind is None:
            raise ValueError("no vision model: the session drives no identification and the store has no board.model"
                             + (" (an identification accepted after the session opened is applied at the hub's next start)" if model_kind(doc) else ""))
        held = {k: geom[k] for k in (GS.SENSE, GS.MECH)} if geom is not None else doc["board"]["model"]  # (the model's numbers only)
        key = hashlib.sha256(json.dumps([kind, held], sort_keys=True, default=str).encode()).hexdigest()
        if key != self._key or self._model is None:  # a new model (a new session's legs, a baseline run, a restore): rebuilt once
            if geom is not None:
                from host.cal.geomjudge import GeomModel as _Geom  # (cv2, scipy: in the child only)
                self._model = _Geom.from_store(geom, self.rig)
            else:
                from host.cal.skipwatch import Model as _Model  # mujoco and numba: loaded here, in the child only
                self._model = _Model.from_store(doc, self.rig)
            self._key, self.kind = key, kind
        return self._model

    def warm(self, call, store_path: str, geom: dict | None = None) -> bool:
        """The model built now (the first judge then costs a solve, not a build); False: there is none to build."""
        try:
            self._model_of(store_path, geom)
        except ValueError:
            return False
        return True

    def judge(self, call, store_path: str, still: dict, geom: dict | None = None) -> dict:
        """One still (`q` rad (6,), `ids`, `px` (k, 2) raw pixels, `mono` s) -> its crank errors (deg, true − read) and its verdict's inputs.
        A still whose rms is above TRUST_PX is not judged: `bad` stays empty (ident/skiprule.Judgement)."""
        model = self._model_of(store_path, geom)
        q = np.asarray(still["q"], float)
        ids = np.asarray(still["ids"], int)
        px = np.asarray(still["px"], float).reshape(-1, 2)
        e, rms, pose = model.judge(q, ids, px)
        bad = [i for i in range(6) if abs(e[i]) >= LIMIT] if rms <= TRUST_PX else []
        plate = None if pose is None else pose.tolist()  # the plate's pose (mm, deg) the still gives, for the host's camera pose (host/sense/campose.py)
        return {"e_deg": e.tolist(), "rms_px": rms, "corners": int(len(ids)), "bad": bad, "q_rad": q.tolist(), "mono": float(still["mono"]),
                "plate": plate}
