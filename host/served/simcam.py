"""The simulated machine's camera frames, made when its tape is (#423): the ideal virtual camera over the twin's plate.

REAL's tape carries camd's frames (host/served/realrecord.py ServedRecording `cam_tap`: the board's corner pixels and the plate pose the judge
gives). A SIM recording must carry the same event, same fields, so the two can be laid side by side. The simulated machine has no camd; its
camera frames (plant/sensor.py, 120 fps) see a ball, and a script has none: `px` is empty. Here, for each of those frames:

    pose  the twin's plate pose at the exposure: the encoders' reads (trim applied) at that instant, through the host's FK on the legs the
          SIM hub drives (the identified legs when the calibration store has an accepted fit, host/emu/geomsim.py, else CAD's)
    px    the board's corners at that pose through the vision calibration (`VirtualCamera`): the store's accepted identification when it has one
          (lens with its distortion, camera pose, the board's map and place: host/sense/board.py VisionBoard), else CAD's camera (the rig's pinhole
          through its two slabs) and the board as printed. Noise-free; a corner is seen when it is on the print and inside the image

A frame that carries a ball keeps its ball pixel (one row); it gets the pose only. Every frame of a simulated run is marked `simulated` (the tape's
field), whatever its pixels are. The model used is in the tape's `meta.camera`. It runs in the certify worker (host/served/realrecord.py make), not
on the tick: 120 frames a second of 137 corners is no work for the tick's GIL.

Gaps, said once (docs/simulation.md "SIM 與 REAL 的相機欄位"): no lens distortion beyond the calibration's, no motion blur or exposure time, no pixel noise, and no
occlusion by the plate's mounts. The plate's sway on its legs (plant/sway.py) is in the ball's path, not in these poses: they are the encoders'.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path

import numpy as np

from core import paths
from core.rig import rig_of
from host.emu import geomread, geomsim
from host.sense.marker import N_IDS
from host.tapes.runlog import RunLog

PX_DIGITS = 4  # the synthetic pixels' rounding (1e-4 px: a thousandth of the camera's own 0.15 deg still noise; a tape of 120 fps x 137 corners stays a few MB)


class VirtualCamera:
    """The ideal camera over the plate: `pixels(pose)` -> (n, 2) pixels of the board's corners at their ids, NaN where one is not on the print or not in the image."""

    def __init__(self, rig: dict, doc: dict | None = None):
        doc = doc or {}
        board = doc.get(geomread.SENSE, {}).get("board")
        if geomread.accepted(doc) and board is not None:
            from host.cal import geomstore as GS  # lazy: defers cv2

            self.vb, self.p = GS.board(doc, rig)
            self.model = "store"
            self.n = self.vb.n
            self.usable = np.asarray(self.vb.target.usable(), bool)
            self.size = (self.vb.cam0.w, self.vb.cam0.h)
        else:
            from host.sense import marker as MR  # lazy: defers cv2
            from hw.camera import Camera  # lazy: defers numba

            self.vb, self.p = None, None
            self.cam = Camera(rig)
            self.local = MR.local_of(self.cam)
            self.model = "cad"
            self.n = N_IDS
            self.usable = np.asarray(MR.USABLE, bool)
            self.size = (self.cam.w, self.cam.h)

    def pixels(self, pose) -> np.ndarray:
        from host.sense import marker as MR  # lazy: defers cv2

        pose = np.asarray(pose, float)
        ids = np.flatnonzero(self.usable)
        out = np.full((self.n, 2), np.nan)
        if self.vb is not None and self.p is not None:
            px = self.vb.predict(pose, self.p, ids)
        else:
            px = MR.pixels(pose, self.cam, self.local[ids])
        w, h = self.size
        seen = (px[:, 0] >= 0) & (px[:, 0] <= w) & (px[:, 1] >= 0) & (px[:, 1] <= h)
        out[ids[seen]] = px[seen]
        return out


_LOG = logging.getLogger(__name__)


def calibration_store(path: Path | None) -> dict:
    """The hub's calibration store as a dict ({} when it has none: the virtual camera is then CAD's). A store that exists but cannot be read
    also gives {} (a recording is never lost to it), and that fallback is logged with its path and cause."""
    p = Path(path) if path is not None else paths.calibration_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        _LOG.warning("virtual camera: calibration store %s cannot be read (%s); using CAD's geometry", p, e)
        return {}


def twin_host(rig: dict):
    """(Host, "identified" | "cad"): the host whose FK is the SIM hub's (host/served/realsession.py: the identified legs when the SIM's identified file is there)."""
    from host.cal import geomstore as GS  # lazy: defers numba
    from host.session.host import Host  # lazy: defers numba

    host = Host(rig)
    try:
        ident = geomsim.load(rig)
    except (
        ValueError
    ):  # (a file of another rig: the hub refuses to start on it; a tape already recorded is not lost to it)
        return host, "cad"
    if ident is None:
        return host, "cad"
    host.use_ik(GS.ik(geomsim.sections(ident), rig))
    return host, "identified"


def plate_poses(run: RunLog, host, t: np.ndarray) -> list:
    """The plate pose (mm, deg) at each host time of `t`, from the run's reads (trim applied) through `host`'s FK: None where the legs have no read yet
    or the FK finds no pose. A leg's angle at t is linear between its reads (held at the ends)."""
    reads = [run.host_reads(leg) for leg in range(run.sent.shape[1])]
    ok = [np.isfinite(q) & np.isfinite(rt) for rt, q in reads]
    if not all(m.any() for m in ok):
        return [None] * len(t)
    cols = [np.interp(t, rt[m], q[m]) for (rt, q), m in zip(reads, ok, strict=True)]
    out: list = []
    for q in np.stack(cols, axis=1):
        pose, why = host.finder.solve(q, host.t)
        out.append(None if why else np.asarray(pose, float).copy())
    return out


def virtual_frames(run: RunLog, rig: dict | None = None, store: Path | None = None) -> tuple[RunLog, dict]:
    """(`run` with its camera frames made the simulated machine's, the tape's `meta.camera`): every frame's `pose` is the twin's, a frame with no ball
    pixel gets the board's corners (`px`), and the run says `frame_simulated`. A run with no frames is returned marked, with the same meta."""
    rig = rig_of() if rig is None else rig
    cam = VirtualCamera(rig, calibration_store(store))
    host, legs = twin_host(rig)
    when = (
        run.frame_truth_t if len(run.frame_truth_t) == len(run.frame_t) else run.frame_t
    )  # (the exposure, else the arrival)
    poses = plate_poses(run, host, np.asarray(when, float)) if len(run.frame_t) else []
    px = [
        (np.round(cam.pixels(p), PX_DIGITS) if p is not None else None) if old is None else old
        for p, old in zip(poses, run.frame_px, strict=True)
    ]
    meta = {
        "source": "simulated",
        "model": cam.model,
        "legs": legs,
        "px_digits": PX_DIGITS,
        "corners": int(cam.usable.sum()),
        "frames": len(run.frame_t),
    }
    if not poses:
        return dataclasses.replace(run, frame_simulated=True), meta
    return dataclasses.replace(run, frame_px=px, frame_pose=poses, frame_simulated=True), meta
