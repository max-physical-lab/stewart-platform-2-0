"""The skip monitor's judge, in a child process of its own (06 P3.7a): one still's crank errors against the board model the calibration
store holds (host/cal/skipwatch.py Model, the same model the baseline fit wrote).

Only this child imports host.cal.skipwatch (mujoco, numba); the server takes numbers back through host/worker.py, never the model. The model is
built once per store content (its board.model's hash), so a still costs one crank-error solve, not a rebuild.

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

from host.cal.calstore import CalStore
from host.cal.skiprule import LIMIT, TRUST_PX

if TYPE_CHECKING:
    from host.cal.skipwatch import Model  # (mujoco and numba: imported here, in the child, only)


class VisionWork:
    def __init__(self, rig: dict):
        self.rig = rig  # (the rig's dict: the worker's args are pickled to the child)
        self._key: str | None = None
        self._model: Model | None = None

    def _model_of(self, store_path: str) -> Model:
        from host.cal.skipwatch import Model as _Model  # mujoco and numba: loaded here, in the child only

        doc = CalStore(Path(store_path)).read()
        m = doc.get("board", {}).get("model")
        key = hashlib.sha256(json.dumps(m, sort_keys=True, default=str).encode()).hexdigest()
        if key != self._key or self._model is None:  # a new board model (a baseline run, a restore): rebuilt once
            self._model, self._key = _Model.from_store(doc, self.rig), key
        return self._model

    def warm(self, call, store_path: str) -> bool:
        """The board model built now (the first judge then costs a solve, not a build); False: the store has no board model."""
        if not isinstance(CalStore(Path(store_path)).read().get("board", {}).get("model"), dict):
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
