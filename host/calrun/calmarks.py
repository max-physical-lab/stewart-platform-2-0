"""A recorded pose-hold routine's tape as what the camera saw at each pose (ident/wiring_motion.py's probe).

`collect_holds` writes per pose its absolute pose, the mean corner pixels of the frames that arrived in that pose's dwell (NaN where a corner was
not seen), and how many frames there were. The dwells are cut from the script's own time 0 (the tape header's script_t0: host s, after the way
home) by host/session/posehold.py windows. `holds` is pure: the frames' arrival times and their padded pixels."""

from __future__ import annotations


import numpy as np

from hwc.ops import durable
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


def collect_holds(tape: str, dest) -> str:
    """The recorded waypoints routine `tape` (host/tapes/tape.py; host/calrun/calroutine.py holds) as camera_holds.npz at
    `dest`: each pose absolute (the routine's poses about home plus `home`), its dwell's corner pixels and its frame count. The poses and the dwell and move come
    from the saved routine's recipe (the run's meta names it by id). ValueError: the tape is not such a run, has no script time 0, or its routine is gone,
    or it did not end `done` (its poses are not where, or not when, the windows say)."""
    from core import paths  # lazy: importing source installs its recorder
    from host.routines import store  # lazy: scipy
    from host.routines.model import AXES  # lazy: scipy
    from host.tapes.runlog import RunLog  # lazy: defers cv2/numba
    from space.scene import home_pose  # lazy: defers numba

    rec = _tape.read(tape)
    m = _tape.run_meta(rec.header)
    t0, played = m.get("script_t0"), m.get("routine")
    if not isinstance(played, dict) or t0 is None:
        raise ValueError(
            f"collect {tape}: not a routine recording with its script time 0 (its header: {sorted(rec.header)})"
        )
    if (ended := (rec.end or {}).get("ended")) != "done":
        raise ValueError(f"collect {tape}: its run did not end done ({ended})")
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
    poses = offsets + home_pose()
    durable.write_file(dest, lambda f: np.savez_compressed(f, poses=poses, px=px, frames=count))
    return str(dest)
