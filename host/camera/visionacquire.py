"""One still for the vision calibration (host/camera/visioncal.py): the next frames camd detects while the plate is
held, the window paired with the mean of the machine's encoder reads over it (at rest one mean stands for every frame). Moved out of the retired skip monitor so the vision
calibration does not depend on the skip judge."""

from __future__ import annotations

import time

import numpy as np

from host.camera import camdfeed
from host.cal.stills import KEYS, stills
from host.link.sessionfeed import machine_feed

FRAMES = 8  # frames per still (host/cal/stills.py keeps a run of at least this many: at camd's detection rate, 15 Hz, a still lasts ~0.55 s)
ACQUIRE_S = 4.0  # s: the frames must come by then (camd detects at its MAX_FPS while asked, 15 Hz): else no still
POLL_WAIT = 0.05  # s: one /detections call waits this long for a new detection; the crank is sampled between calls


def acquire(live, frames: int = FRAMES, on_frame=None, tau: float = 0.0) -> dict:
    """One still: examine windows of `frames` detections until one qualifies or the deadline, the window paired with the mean, per leg, of the machine's stamped
        encoder reads at the window's exposures (arrival − tau; host/link/readhist.py: the status is fed in as it is polled; a leg no frame has a trusted read
        for leaves the window unpaired, and a still cannot run through it).
        -> the still as the worker takes it (q, ids, px, mono, frames), or, when no still of `frames` frames was taken, {seen, corners, paired}:
        whether any frame saw the board, the most corners one saw, and how many frames had the encoders' reads around their exposure (not seen:
        neither target is in view; seen but none paired: no reads to pair; else no run qualified; host/camera/visioncal.py why). on_frame(k): after
    each frame (k of `frames`). The skip monitor's and the vision calibration's (host/camera/visioncal.py)."""
    reads = machine_feed(lambda: live.session)
    since = camdfeed.head()  # the frames from now on: nothing kept from before
    rows = []
    window = []
    reads.start()
    try:
        end = time.monotonic() + ACQUIRE_S
        while time.monotonic() < end:
            got = camdfeed.detections(since, POLL_WAIT)
            if got.get("gap"):
                window.clear()
            for d in got["dets"]:
                since = d["seq"]
                row = {
                    "t": d["mono"],
                    "mono": d["mono"],
                    "ids": d["ids"],
                    "px": d["px"],
                    "sids": d.get("sids") or [],
                    "spx": d.get("spx") or [],
                }
                rows.append(row)
                window.append(row)
                window = window[-frames:]
                if on_frame is not None and len(rows) <= frames:
                    on_frame(len(rows))
                if len(window) < frames:
                    continue
                reads.feed_once()
                found = _find(window, reads, tau)
                if found is not None:
                    return found
        reads.feed_once()
        if len(rows) < frames:
            return _missed(rows, 0)
        _pair(rows, reads, tau)
        paired = sum("q" in row for row in rows)
        return _missed(rows, paired, reads.why(rows[-1]["mono"] - tau) if rows and not paired else None)
    finally:
        reads.stop()


def _pair(rows, reads, tau):
    """Each row's crank angles: the mean, per leg, of the encoder reads at the rows' exposures. The rows are one still's window, and the plate is at
    rest in it (the camera's corners hold still: host/cal/stills.py), so one mean stands for every frame. A leg no frame has a read for leaves
    the rows unpaired; a frame missing some legs is not dropped on its own."""
    if not rows:
        return
    got = np.array(
        [reads.at([row["mono"] - tau])[0][0] for row in rows], float
    )  # (rows, 6): NaN where a read is not trusted
    seen = np.isfinite(got)
    count = seen.sum(axis=0)
    mean = np.divide(np.where(seen, got, 0.0).sum(axis=0), count, out=np.full(6, np.nan), where=count > 0)
    for row in rows:
        if np.isfinite(mean).all():
            row["q"] = mean.tolist()
        else:
            row.pop("q", None)


def _find(rows, reads, tau):
    _pair(rows, reads, tau)
    found = stills(rows) or stills(rows, "stickers")
    if not found:
        return None
    s = max(found, key=lambda still: still.frames)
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
