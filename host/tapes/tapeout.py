"""The tape's channels (`sp2.tape/1`): what each tick line's fields are (in the header's `channels`), and
`write_run`, the batch writer of a script recording (host/tapes/runlog.py Run.from_tape reads it back)."""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

import numpy as np

LEGS_CHANNELS = {"tick": [
    {"name": "theta_cmd", "shape": [6], "unit": "deg", "frame": "leg theta"},
    {"name": "theta_read", "shape": [6], "unit": "deg", "frame": "leg theta"},
    {"name": "c_deg", "shape": [6], "unit": "deg", "frame": "crank (sent)"},
    {"name": "r_deg", "shape": [6], "unit": "deg", "frame": "crank (read, raw encoder)"},
    {"name": "g474_t", "shape": [6], "unit": "s", "frame": "G474 clock"},
    {"name": "state", "shape": [], "unit": ""},
    {"name": "drives", "shape": [6], "unit": ""},
    {"name": "fault", "shape": [], "unit": ""},
    {"name": "phase", "shape": [], "unit": ""},
    {"name": "prog", "shape": [], "unit": "s"},
    {"name": "rate", "shape": [], "unit": ""},
]}

SCRIPT_CHANNELS = {
    "tick": [
        {"name": "t", "shape": [], "unit": "s", "frame": "host clock"},
        {"name": "sent", "shape": [6], "unit": "rad", "frame": "crank (sent)"},
        {"name": "setpoint", "shape": [6], "unit": "mm, deg", "frame": "pose setpoint"},
        {"name": "stamp", "shape": [6], "unit": "s", "frame": "G474 clock"},
        {"name": "theta", "shape": [], "unit": "s", "frame": "G474 minus host"},
        {"name": "read_q", "shape": [6], "unit": "rad", "frame": "crank (read, raw encoder)"},
    ],
    "event": {"frame": "camera frame: t_ready, t_exp (sim only), px", "health": "one G474 HEALTH frame: t, core, leg",
              "sent": "one sent sample of the runner's log: t, q (rad)"},
}


def _num(x: float) -> float | None:
    """A finite float, or None (JSON has no NaN): the tape keeps what the run had, the reader turns None back into NaN."""
    return float(x) if np.isfinite(x) else None


def _row(a) -> list:
    return [_num(v) for v in np.asarray(a, float).ravel()]


def _tick(run, i: int) -> dict:
    return {"kind": "tick", "t": _num(run.tick_t[i]), "sent": _row(run.sent[i]), "setpoint": _row(run.setpoint[i]),
            "stamp": _row(run.stamp[i]), "theta": _num(run.theta[i]), "read_q": _row(run.read_q[i])}


def _frames(run) -> list[dict]:
    truth = run.frame_truth_t
    out = []
    for i, t in enumerate(run.frame_t):
        px = run.frame_px[i]
        exp = _num(truth[i]) if i < len(truth) else None
        out.append({"kind": "event", "type": "frame", "t_ready": _num(t), "t_exp": exp,
                    "px": None if px is None else [_row(p) for p in np.asarray(px, float).reshape(-1, 2)]})
    return out


def _health(run) -> list[dict]:
    h = run.health
    if not h.present:
        return []
    return [{"kind": "event", "type": "health", "t": _num(h.t[k]), "core": {f: int(v[k]) for f, v in h.core.items()},
             "leg": {f: [int(x) for x in v[k]] for f, v in h.leg.items()}} for k in range(len(h.t))]


def _sent(sent) -> list[dict]:
    return [] if sent is None else [{"kind": "event", "type": "sent", "t": _num(t), "q": _row(q)} for t, q in sent]


def write_run(path: Path, header: dict, run, *, trim, loop, ended, sent=None) -> Path:
    """The run as one tape (`sp2.tape/1`, gzip): the header; a tick line per tick (unrounded, NaN as null); a frame and a health event
    per camera frame and HEALTH frame; the runner's sent samples when given; the end line (`ended`, the loop over the run, the trim).
    Written to <path>.part and renamed: an existing <path> is FileExistsError, never replaced (a recording is not overwritten)."""
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"{path}: a recording of that name is there")
    part = path.with_name(path.name + ".part")
    end = {"kind": "end", "ended": ended, "trim": None if trim is None else _row(trim), "loop": loop, "ticks": len(run.tick_t),
           "frames": len(run.frame_t), "dropped": 0, "sent_samples": None if sent is None else len(sent)}  # (null: no sender was tapped)
    try:
        with gzip.open(part, "wt") as f:
            f.write(json.dumps({"kind": "header", **header, "health_present": bool(run.health.present)}, allow_nan=False) + "\n")
            for i in range(len(run.tick_t)):
                f.write(json.dumps(_tick(run, i), allow_nan=False) + "\n")
            for line in [*_frames(run), *_health(run), *_sent(sent), end]:
                f.write(json.dumps(line, allow_nan=False) + "\n")
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return path
