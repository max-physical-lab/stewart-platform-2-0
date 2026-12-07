"""The skip monitor's judge, in a child process of its own: one still's crank errors against the legs the host drives: the
geometric identification the session applies (host/rules/applied.py geom, passed with each still: host/cal/geomjudge.py GeomModel, 12-01), else
the board model the baseline fit wrote in the store (host/calrun/skipwatch.py Model). The judge never takes an identification the host does not
drive (one accepted after the session opened is the next session's): its errors are in the host's frame. `model_kind` says what a store holds.

Only this child imports the models (mujoco, cv2, scipy, and the identified legs' kernels); the server takes numbers back through host/base/worker.py, never the model. The
model is built once per store content (the hash of the sections it is made from), so a still costs one crank-error solve, not a rebuild.

    w = judge_worker(rig)      (a lazy worker: no child until the first judgement, none after IDLE_S without one; the one place it is made)
    w.call("judge", store_path, still, geom).result()   -> {e_deg, rms_px, corners, bad, q_rad, mono, plate}   (geom: applied_geom(live);
                                                        plate: the still's pose (mm, deg), None on the board model)

The child (~148 MB, 12-07 felix) lives only while there is something to judge: the slip guard's stream (host/camera/visioncal.py: from the hub's
start, #374) submits each detection the camera makes, so with a board in view the judge runs on and is never idle; with none (camd down, the
board out of view, too few corners, no trusted reads) nothing is submitted and the child ends after IDLE_S. The first detection after such a gap
starts it again: the slip guard's rows then come START_S late, once, and the stream keeps the detections meanwhile (its pending queue holds
PENDING of them: host/camera/visionstream.py). No warm-up: a warm-up would start the child at the hub's start whatever the camera sees.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np


from host.base.worker import Worker, idle_after
from host.emu import geomread
from host.cal.calstore import CalStore
from host.cal.skiprule import LIMIT, TRUST_PX
from host.cal.geomjudge import GeomModel as _Geom

if TYPE_CHECKING:
    from host.cal.geomjudge import GeomModel
    from host.calrun.skipwatch import Model  # (mujoco and numba: imported here, in the child, only)


START_S = 1.0  # s: the first judgement's latency on a cold child (spawn, imports, the board model's build, one solve): 0.89–0.92 s measured over 6 starts (oscar, 12-07)
IDLE_S = idle_after(START_S)  # s: a child is kept this long after its last judgement (host/base/worker.py idle_after)


def judge_worker(rig: dict) -> Worker:
    """The judge's worker: lazy, one place that says how (the session's shared judge, host/served/realbuild.py, and a user's own, host/camera/visioncal.py)."""
    return Worker("host.camera.visionwork:VisionWork", rig, idle=IDLE_S)


def model_kind(doc: dict) -> str | None:
    """Which model judges a still: "geom" (the store's accepted geometric identification, host/cal/geomjudge.py), else "board" (the
    vision fit's board.model, host/calrun/skipwatch.py Model), else None (none installed)."""
    if geomread.accepted(doc):
        return "geom"
    return "board" if isinstance(doc.get("board", {}).get("model"), dict) else None


def applied_geom(live) -> dict | None:
    """The identification the live session's host drives (host/rules/applied.py geom), None: CAD's (or no session)."""
    return live.session.applied.geom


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
            raise ValueError(
                "no vision model: the session drives no identification and the store has no board.model"
                + (" (an identification accepted after the session opened is applied at the hub's next start)" if model_kind(doc) else "")
            )
        held = {k: geom[k] for k in (geomread.SENSE, geomread.MECH)} if geom is not None else doc["board"]["model"]  # (the model's numbers only)
        key = hashlib.sha256(json.dumps([kind, held], sort_keys=True, default=str).encode()).hexdigest()
        if key != self._key or self._model is None:  # a new model (a new session's legs, a baseline run, a restore): rebuilt once
            if geom is not None:
                self._model = _Geom.from_store(geom, self.rig)
            else:
                from host.calrun.skipwatch import Model as _Model  # mujoco and numba: loaded here, in the child only  # lazy: defers cv2/numba

                self._model = _Model.from_store(doc, self.rig)
            self._key, self.kind = key, kind
        return self._model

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
        return {"e_deg": e.tolist(), "rms_px": rms, "corners": int(len(ids)), "bad": bad, "q_rad": q.tolist(), "mono": float(still["mono"]), "plate": plate}
