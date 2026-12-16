"""The marker recordings' collect (the recorders' camera and latency stages): a recorded waypoints or excite routine's tape as the
files ident's analysers read.

- camera_holds.npz (ident/step_camera.py): per pose its absolute pose, the mean corner pixels of the frames that arrived in that pose's
  dwell (NaN where a corner was not seen), and how many frames there were. The dwells are cut from the script's own time 0 (the tape
  header's script_t0: host s, after the way home) by host/session/posehold.py windows.
- latency.npz (ident/latency.py): the excite run's Run file, as the servo recorder's collect writes it.

Pure given the arrays: `holds` takes the frames' arrival times and their padded pixels; the tape is read in `collect_holds` and `collect`.
Both read a tape whole: a served hub runs `collect` in its run-files child, never on its own threads (#872)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from core import durable
from host.session.posehold import windows
from host.tapes import tape as _tape


def holds(frame_t, frame_px, t0: float, poses, dwell: float, move: float) -> tuple[np.ndarray, np.ndarray]:
    """(px (n, N, 2), frames (n,)) of each pose's dwell: its frames' mean corner pixels (mid-dwell is not used: all the frames of the
    dwell), the frames that arrived between t0 + a and t0 + b for the dwell (a, b) in script time."""
    from host.sense.marker import (
        N_IDS,
        mean_seen,
    )  # the marker module loads the camera model: only when collecting  # lazy: defers cv2/numba

    n = len(poses)
    px = np.full((n, N_IDS, 2), np.nan)
    count = np.zeros(n, int)
    for k, (a, b) in enumerate(windows(n, dwell, move)):
        sel = [p for t, p in zip(frame_t, frame_px, strict=True) if p is not None and t0 + a <= t < t0 + b]
        count[k] = len(sel)
        if sel:
            px[k] = mean_seen(sel)
    return px, count


MIN_FRAMES = 20  # the landed plate's frames the homing document needs (ident/step_homing.py: the mean of >= 20 frames)


def homing_doc(read_q, frame_px) -> dict:
    """The homing file of the landing state (ident/step_homing.py analyse_homing): the encoders' mean crank angles (rad) and the board's
    mean corners over the frames seen, NaN where a corner was not. ValueError under MIN_FRAMES frames: the board is not in view."""
    from host.sense.marker import (
        mean_seen,
    )  # the marker module loads the camera model: only when collecting  # lazy: defers cv2/numba

    px = [p for p in frame_px if p is not None]
    if len(px) < MIN_FRAMES:
        raise ValueError(
            f"homing: {len(px)} frames with the board in view (want {MIN_FRAMES}): the board is not in view on the plate"
        )
    q = np.asarray(read_q, float)
    return {"q_read_rad": q.mean(axis=0).tolist(), "px": mean_seen(px).tolist(), "frames": len(px)}


def collect_holds(tape: str, dest) -> str:
    """The recorded waypoints routine `tape` (host/tapes/tape.py; the recorders' camera and leg-mapping stages: host/calrun/calroutine.py) as camera_holds.npz at
    `dest`: each pose absolute (the routine's poses about home plus `home`), its dwell's corner pixels and its frame count. The poses and the dwell and move come
    from the saved routine's recipe (the run's meta names it by id). ValueError: the tape is not such a run, has no script time 0, or its routine is gone."""
    from core import paths  # lazy: importing source installs its recorder
    from host.cal.calibrate import HOME  # lazy: defers numba
    from host.routines import store  # lazy: scipy
    from host.routines.model import AXES  # lazy: scipy
    from host.tapes.runlog import RunLog  # lazy: defers cv2/numba

    rec = _tape.read(tape)
    m = _tape.run_meta(rec.header)
    t0, played = m.get("script_t0"), m.get("routine")
    if not isinstance(played, dict) or t0 is None:
        raise ValueError(
            f"collect {tape}: not a routine recording with its script time 0 (its header: {sorted(rec.header)})"
        )
    try:
        doc = store.meta(paths.routines_dir(), played["name"])
    except FileNotFoundError as e:
        raise ValueError(f"collect {tape}: {e}") from e
    recipe = doc.get("recipe") or {}
    if doc["id"] != played["id"] or recipe.get("gen") != "waypoints":
        raise ValueError(
            f"collect {tape}: its routine {played['name']!r} is not the waypoints routine that was recorded"
        )
    pts = recipe["params"]["points"]
    dwell, move = pts[0]["dwell"], pts[0]["move"]
    if any(r["dwell"] != dwell or r["move"] != move for r in pts):
        raise ValueError(
            f"collect {tape}: the poses are not each reached in one move and held one dwell (the windows say where a dwell is)"
        )
    offsets = np.array([[r[a] for a in AXES] for r in pts], float)
    run = RunLog.from_tape(tape)
    px, count = holds(run.frame_t, run.frame_px, float(t0), offsets, float(dwell), float(move))
    poses = offsets + HOME
    durable.write_file(dest, lambda f: np.savez_compressed(f, poses=poses, px=px, frames=count))
    return str(dest)


def collect(tape: str, dest: str, holds_only: bool) -> dict[str, str]:
    """The analyser's file of the finished recording `tape`, written at `dest`: the dwells of a pose-hold routine (collect_holds), or with
    `holds_only` False the whole Run (host/tapes/runlog.py RunLog.save). The reply of calrun.record's `collect`."""
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    if holds_only:
        collect_holds(tape, dest)
    else:
        from host.tapes.runlog import RunLog  # lazy: defers cv2/numba

        RunLog.from_tape(tape).save(dest)
    return {"file": dest}
