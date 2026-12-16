"""The skip monitor's judge, in a child process of its own: one still's crank errors against the legs the host drives, by the geometric
identification the session applies (host/rules/applied.py geom, passed with each still: host/cal/geomjudge.py GeomModel, 12-01).
The judge never takes an identification the host does not drive (one accepted after the session opened is the next session's): its errors
are in the host's frame. No accepted identification, no judgement.

Only this child imports the model (the identified legs' kernels, host/cal/geomjudge.py); the server takes numbers back through
host/base/worker.py, never the model. The model is built once per identification (the hash of the sections it is made from), so a still
costs one crank-error solve, not a rebuild.

    w = judge_worker(rig)      (a lazy worker: no child until the first judgement, none after IDLE_S without one; the one place it is made)
    w.call("judge", still, geom).result()   -> {e_deg, rms_px, corners, bad, q_rad, mono, plate}   (geom: applied_geom(live);
                                                        plate: the still's pose (mm, deg), None when the still gives none)

The child (~148 MB, 12-07 felix) lives only while there is something to judge: the slip guard's stream (host/camera/visioncal.py: from the hub's
start, #374) submits each detection the camera makes, so with a board in view the judge runs on and is never idle; with none (camd down, the
board out of view, too few corners, no trusted reads) nothing is submitted and the child ends after IDLE_S. The first detection after such a gap
starts it again: the slip guard's rows then come START_S late, once, and the stream keeps the detections meanwhile (its pending queue holds
PENDING of them: host/camera/visionstream.py). No warm-up: a warm-up would start the child at the hub's start whatever the camera sees.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np


from host.base.worker import Worker, idle_after
from host.emu import geomread
from host.cal.visionlimits import LIMIT, TRUST_PX
from host.cal.geomjudge import GeomModel as _Geom


START_S = 1.0  # s: the first judgement's latency on a cold child (spawn, imports, the model's build, one solve): 0.89–0.92 s measured over 6 starts (oscar, 12-07)
IDLE_S = idle_after(START_S)  # s: a child is kept this long after its last judgement (host/base/worker.py idle_after)


def judge_worker(rig: dict) -> Worker:
    """The judge's worker: lazy, one place that says how (the session's shared judge, host/served/realbuild.py, and a user's own, host/camera/visioncal.py)."""
    return Worker("host.camera.visionwork:VisionWork", rig, idle=IDLE_S)


def applied_geom(live) -> dict | None:
    """The identification the live session's host drives (host/rules/applied.py geom), with the stickers' map the session applies beside it (the
    judge's second target, #1030); None: CAD's (or no session)."""
    ap = live.session.applied
    if ap.geom is None or ap.stickers is None:
        return ap.geom
    return {**ap.geom, "stickers": ap.stickers}


class VisionWork:
    def __init__(self, rig: dict):
        self.rig = rig  # (the rig's dict: the worker's args are pickled to the child)
        self._key: str | None = None
        self._model: _Geom | None = None
        self.kind: str | None = None  # "geom" once a model is built (camtrack's report)

    def _model_of(self, geom: dict | None) -> _Geom:
        if geom is None:
            raise ValueError(
                "no vision model: the session drives no accepted identification (one must be accepted before a judgement)"
            )
        held = {
            k: geom.get(k) for k in (geomread.SENSE, geomread.MECH, "stickers")
        }  # (the model's numbers only: the legs, the board, the stickers' map)
        key = hashlib.sha256(json.dumps(held, sort_keys=True, default=str).encode()).hexdigest()
        if (
            key != self._key or self._model is None
        ):  # a new identification (a new session's legs, a restore): rebuilt once
            self._model = _Geom.from_store(geom, self.rig)
            self._key, self.kind = key, "geom"
        return self._model

    def judge(self, call, still: dict, geom: dict | None = None) -> dict:
        """One still (`q` rad (6,), `ids`, `px` (k, 2) raw pixels of the board's corners, `sids`, `spx` the stickers' (camd's; none from an older
        camd), `mono` s) -> its crank errors (deg, true − read) and its verdict's inputs.
        A still whose rms is above TRUST_PX is not judged: `bad` stays empty (host/cal/visionlimits.py)."""
        model = self._model_of(geom)
        q = np.asarray(still["q"], float)
        ids = np.asarray(still["ids"], int)
        px = np.asarray(still["px"], float).reshape(-1, 2)
        sids = np.asarray(still.get("sids") or [], int)
        spx = np.asarray(still.get("spx") or [], float).reshape(-1, 2)
        e, rms, pose = model.judge(q, ids, px, sids, spx)
        bad = [i for i in range(6) if abs(e[i]) >= LIMIT] if rms <= TRUST_PX else []
        plate = (
            None if pose is None else pose.tolist()
        )  # the plate's pose (mm, deg) the still gives, for the host's camera pose (host/sense/campose.py)
        return {
            "e_deg": e.tolist(),
            "rms_px": rms,
            "corners": int(len(ids)),
            "sticker_corners": int(len(sids)),
            "target": model.pick(
                len(ids), len(sids)
            ),  # (the board, or the stickers when it is off: a still of the stickers decides whole turns only)
            "bad": bad,
            "q_rad": q.tolist(),
            "mono": float(still["mono"]),
            "plate": plate,
        }
