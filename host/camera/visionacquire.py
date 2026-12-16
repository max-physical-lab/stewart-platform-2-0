"""One still for the vision calibration (host/camera/visioncal.py): the next frames camd detects while the plate is
held, each paired with the machine's encoder reads at its exposure. Moved out of the retired skip monitor so the vision
calibration does not depend on the skip judge."""

from __future__ import annotations

import time

import numpy as np

from host.camera import camdfeed
from host.cal.stills import KEYS, stills
from host.link.readhist import machine_feed

FRAMES = 8  # frames per still (host/cal/stills.py keeps a run of at least this many: at camd's detection rate, 15 Hz, a still lasts ~0.55 s)
ACQUIRE_S = 4.0  # s: the frames must come by then (camd detects at its MAX_FPS while asked, 15 Hz): else no still
POLL_WAIT = 0.05  # s: one /detections call waits this long for a new detection; the crank is sampled between calls


def acquire(live, frames: int = FRAMES, on_frame=None, tau: float = 0.0) -> dict:
    """One still: the next `frames` detections camd makes from now, each paired with the crank angles at its exposure (arrival − tau) from
        the machine's stamped encoder reads (host/link/readhist.py: the status is fed in as it is polled; a frame with no trusted reads around its
        exposure has no q, and a still cannot run through it).
        -> the still as the worker takes it (q, ids, px, mono, frames), or, when no still of `frames` frames was taken, {seen, corners, paired}:
        whether any frame saw the board, the most corners one saw, and how many frames had the encoders' reads around their exposure (not seen:
        the board is not in view; seen but none paired: no reads to pair; else the plate moved; host/camera/visioncal.py why). on_frame(k): after
    each frame (k of `frames`). The skip monitor's and the vision calibration's (host/camera/visioncal.py)."""
    reads = machine_feed(lambda: live.session)
    since = camdfeed.head()  # the frames from now on: nothing kept from before
    rows = []
    reads.start()
    try:
        end = time.monotonic() + ACQUIRE_S
        while len(rows) < frames and time.monotonic() < end:
            got = camdfeed.detections(since, POLL_WAIT)
            for d in got["dets"][: frames - len(rows)]:
                since = d["seq"]
                rows.append(
                    {
                        "t": d["mono"],
                        "mono": d["mono"],
                        "ids": d["ids"],
                        "px": d["px"],
                        "sids": d.get("sids") or [],
                        "spx": d.get("spx") or [],
                    }
                )
                if on_frame is not None:  # (the caller's progress: frame k of `frames`)
                    on_frame(len(rows))
        reads.feed_once()  # the last frame's exposure needs the reads after it
    finally:
        reads.stop()
    rows = rows[:frames]
    if len(rows) < frames:  # (the frames did not come in ACQUIRE_S: no still)
        return _missed(rows, 0)
    for r in rows:
        q, _ = reads.at([r["mono"] - tau])
        if np.isfinite(q).all():
            r["q"] = q[0].tolist()
    found = stills(rows) or stills(
        rows, "stickers"
    )  # (the board's corners when it is on, else the stickers', #1030: host/cal/geomjudge.py target)
    if not found:
        paired = sum("q" in r for r in rows)
        return _missed(rows, paired, None if paired else reads.why(rows[-1]["mono"] - tau))
    s = max(found, key=lambda s: s.frames)
    ik, pk = KEYS[s.target]
    return {
        "q": s.q.tolist(),
        "ids": [],
        "px": [],
        "sids": [],
        "spx": [],
        ik: s.ids.tolist(),
        pk: s.px.tolist(),
        "mono": float(s.t[1]),
        "frames": s.frames,
    }


def _missed(rows: list[dict], paired: int, reads_why: str | None = None) -> dict:
    """No still: whether any frame saw the board or the stickers, the most corners of each one frame saw, how many frames had reads (and, with
    none, why the reads did not pair)."""
    out = {"seen": _seen(rows), "corners": _most(rows, "ids"), "sticker_corners": _most(rows, "sids"), "paired": paired}
    return out if reads_why is None else {**out, "reads": reads_why}


def _seen(rows: list[dict]) -> bool:
    """Any frame saw the plate's board or its stickers."""
    return any(len(r["ids"]) or len(r["sids"]) for r in rows)


def _most(rows: list[dict], key: str) -> int:
    return max((len(r[key]) for r in rows), default=0)
