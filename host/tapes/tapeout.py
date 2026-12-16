"""The tape's channels (`sp2.tape/1`): what each tick line's fields are (in the header's `channels`), and
`write_run`, the batch writer of a script recording (host/tapes/runlog.py Run.from_tape reads it back)."""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from host.tapes import sources
from host.tapes.columns import DET
from host.tapes.jsonsafe import json_safe

LEGS_CHANNELS = {
    "tick": [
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
    ]
}

SCRIPT_CHANNELS = {
    "tick": [f.channel() for f in sources.TICK_FIELDS],
    "event": {s.line: s.about for s in sources.EVENT_SOURCES},
}


def _row(a) -> list:
    """A row of numbers for JSON: a non-finite one is null (the tape keeps what the run had; the reader turns None back into NaN).
    Through `tolist` then json_safe: 0.36 times the time of a per-element float check (20000 rows of 6, with NaNs)."""
    return json_safe(np.asarray(a, float).ravel().tolist())


def _tick(run, i: int) -> dict:
    return {
        "kind": "tick",
        "t": json_safe(run.tick_t[i]),
        "sent": _row(run.sent[i]),
        "setpoint": _row(run.setpoint[i]),
        "stamp": _row(run.stamp[i]),
        "theta": json_safe(run.theta[i]),
        "read_q": _row(run.read_q[i]),
    }


def detection(row) -> dict:
    """The frame line's detection keys that were said (host/tapes/columns.py DET)."""
    said = {k: float(v) for k, v in zip(DET, row, strict=True) if not math.isnan(v)}
    acquire = said.pop("acquire", None)
    out: dict = {k: int(v) if k.startswith("drop_") else v for k, v in said.items()}
    if acquire is not None:
        out["mode"] = "acquire" if acquire else "track"
    return out


def _frames(run) -> Iterator[dict]:
    truth, poses = run.frame_truth_t, run.frame_pose
    for i, t in enumerate(run.frame_t):
        px = run.frame_px[i]
        exp = json_safe(truth[i]) if i < len(truth) else None
        pose = poses[i] if i < len(poses) else None
        said = detection(run.frame_det[i]) if i < len(run.frame_det) else {}
        yield {
            "kind": "event",
            "type": "frame",
            "t_ready": json_safe(t),
            "t_exp": exp,
            "px": None if px is None else [_row(p) for p in np.asarray(px, float).reshape(-1, 2)],
            "pose": None if pose is None else _row(pose),
            "simulated": bool(run.frame_simulated),
            **said,
        }


def _health(run) -> Iterator[dict]:
    h = run.health
    if not h.present:
        return
    for k in range(len(h.t)):
        yield {
            "kind": "event",
            "type": "health",
            "t": json_safe(h.t[k]),
            "core": {f: int(v[k]) for f, v in h.core.items()},
            "leg": {f: [int(x) for x in v[k]] for f, v in h.leg.items()},
        }


def _sent(sent) -> Iterator[dict]:
    for t, q in [] if sent is None else sent:
        yield {"kind": "event", "type": "sent", "t": json_safe(t), "q": _row(q)}


def _logs(events) -> Iterator[dict]:
    for ev in [] if events is None else events:
        if (
            ev["kind"] == "aux"
        ):  # an ESP line as the link filed it (host/served/realrecord.py _aux): raw, parsed by host/sense/imumount.py
            yield {"kind": "event", "type": "aux", "t": json_safe(ev["t"]), "seq": ev["seq"], "text": ev["text"]}
            continue
        if (
            ev["kind"] == "stream_in"
        ):  # a stream target as it arrived (host/served/realrecord.py arrived): its own type, not a log line
            yield {
                "kind": "event",
                "type": "stream_in",
                "t": json_safe(ev["t"]),
                "ask": ev["ask"],
                "target": json_safe(ev["target"]),
                "omega": ev.get("omega"),
            }
            continue
        fields = {k: v for k, v in ev.items() if k not in ("t", "kind")}
        yield {
            "kind": "event",
            "type": "log",
            "t": json_safe(ev["t"]),
            "what": ev["kind"],
            "fields": json_safe(json.loads(json.dumps(fields, default=str))),
        }


def write_run(path: Path, header: dict, run, *, trim, loop, ended, sent=None, events=None, events_dropped=0) -> Path:
    """The run as one tape (`sp2.tape/1` lines in MCAP, host/tapes/mcaptape.py): the header; a tick line per tick (unrounded, NaN as null); a frame and a health event
    per camera frame and HEALTH frame; the runner's sent samples when given; the session's event-log lines when given; the end line (`ended`, the loop over the run, the trim).
    Written through core/durable.py as a stream (a temporary file, flushed, renamed): an existing <path> is FileExistsError, never replaced
    (a recording is not overwritten). Off the hot path: a recording is saved by the certify worker once per run."""
    from host.tapes import (
        mcaptape,
    )  # lazy: only the process that writes a tape loads the mcap package (the hub's run-files child)

    end = {
        "kind": "end",
        "ended": ended,
        "trim": None if trim is None else _row(trim),
        "loop": loop,
        "ticks": len(run.tick_t),
        "frames": len(run.frame_t),
        "dropped": 0,
        "sent_samples": None if sent is None else len(sent),  # (null: no sender was tapped)
        "log_events": None if events is None else sum(e["kind"] not in ("stream_in", "aux") for e in events),
        "log_events_dropped": events_dropped,  # (null: no log was tapped)
        "stream_in": None if events is None else sum(e["kind"] == "stream_in" for e in events),
        "aux": None if events is None else sum(e["kind"] == "aux" for e in events),
    }

    head = {"kind": "header", **header, "health_present": bool(run.health.present)}
    ticks = (_tick(run, i) for i in range(len(run.tick_t)))
    lines = itertools.chain((head,), ticks, _frames(run), _health(run), _sent(sent), _logs(events), (end,))
    return mcaptape.write(Path(path), lines)  # the commit is an atomic create: FileExistsError when <path> is there
