"""The tape's channels (`sp2.tape/1`): what each tick line's fields are (in the header's `channels`), and
`write_run`, the batch writer of a script recording (host/tapes/runlog.py Run.from_tape reads it back)."""

from __future__ import annotations

import gzip
import io
import itertools
import json
from collections.abc import Iterator
from pathlib import Path
from typing import IO

import numpy as np

from core import durable
from host.tapes.tape import json_safe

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
    "tick": [
        {"name": "t", "shape": [], "unit": "s", "frame": "host clock"},
        {"name": "sent", "shape": [6], "unit": "rad", "frame": "crank (sent)"},
        {"name": "setpoint", "shape": [6], "unit": "mm, deg", "frame": "pose setpoint"},
        {"name": "stamp", "shape": [6], "unit": "s", "frame": "G474 clock"},
        {"name": "theta", "shape": [], "unit": "s", "frame": "G474 minus host"},
        {"name": "read_q", "shape": [6], "unit": "rad", "frame": "crank (read, raw encoder)"},
    ],
    "event": {
        "frame": "camera frame: t_ready (host s it arrived), t_exp (the exposure: the simulated camera's true one; REAL's, arrival − τ, meta.camera.tau_s), px "
        "(the board's corners at their ChArUco ids, NaN: unseen or not printed; one row: the ball; null: none seen), pose (the plate pose it carries, mm and deg, the host's frame: "
        "REAL's the camera's own measurement through the judge, SIM's the twin's at the exposure; null: none), simulated (true: the simulated machine's, "
        "pixels from the virtual camera, host/served/simcam.py; false: a real camera's) (#423; add-only: a tape from before has no `pose` or `simulated`)",
        "health": "one G474 HEALTH frame: t, core, leg",
        "sent": "one sent sample of the runner's log: t, q (rad)",
        "log": "one line of the session's event log (a mode, a move, a power change, a Stop…): t (link s), what (its kind), fields",
        "stream_in": "one stream target as it reached the host: t (link s), ask (the page's command count), target (mm, deg), omega (the bandwidth it set, rad/s; null: none)",
        "aux": "one ESP32-C3 line through the G474's AUX as the link filed it: t (link s, its arrival), seq (the G474's 16-bit count), text (raw: `imu ...` samples at the ranges in force: meta.imu_cfg as the run began (absent: no ESP link), then each later `ok imu ...` range answer; boots; not the heartbeat `ESP,...`). Read by host/tapes/imutape.py (one path for a SIM and a REAL tape)",
    },
}


GZIP_LEVEL = 6  # the tape's gzip level: level 9 took 9.96 s for 21.89 MB, level 6 5.54 s for 22.11 MB (+1.0 %) (#493, measured on a 24,000-tick run)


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


def _frames(run) -> Iterator[dict]:
    truth, poses = run.frame_truth_t, run.frame_pose
    for i, t in enumerate(run.frame_t):
        px = run.frame_px[i]
        exp = json_safe(truth[i]) if i < len(truth) else None
        pose = poses[i] if i < len(poses) else None
        yield {
            "kind": "event",
            "type": "frame",
            "t_ready": json_safe(t),
            "t_exp": exp,
            "px": None if px is None else [_row(p) for p in np.asarray(px, float).reshape(-1, 2)],
            "pose": None if pose is None else _row(pose),
            "simulated": bool(run.frame_simulated),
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
        if ev["kind"] == "aux":  # an ESP line as the link filed it (host/served/realrecord.py _aux): raw, parsed by host/sense/imumount.py
            yield {"kind": "event", "type": "aux", "t": json_safe(ev["t"]), "seq": ev["seq"], "text": ev["text"]}
            continue
        if ev["kind"] == "stream_in":  # a stream target as it arrived (host/served/realrecord.py arrived): its own type, not a log line
            yield {"kind": "event", "type": "stream_in", "t": json_safe(ev["t"]), "ask": ev["ask"], "target": json_safe(ev["target"]), "omega": ev.get("omega")}
            continue
        fields = {k: v for k, v in ev.items() if k not in ("t", "kind")}
        yield {"kind": "event", "type": "log", "t": json_safe(ev["t"]), "what": ev["kind"], "fields": json_safe(json.loads(json.dumps(fields, default=str)))}


def write_run(path: Path, header: dict, run, *, trim, loop, ended, sent=None, events=None, events_dropped=0) -> Path:
    """The run as one tape (`sp2.tape/1`, gzip): the header; a tick line per tick (unrounded, NaN as null); a frame and a health event
    per camera frame and HEALTH frame; the runner's sent samples when given; the session's event-log lines when given; the end line (`ended`, the loop over the run, the trim).
    Written through core/durable.py as a stream (a temporary file, flushed, renamed): an existing <path> is FileExistsError, never replaced
    (a recording is not overwritten). Off the hot path: a recording is saved by the certify worker once per run."""
    path = Path(path)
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

    def body(raw: IO[bytes]) -> None:
        with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=GZIP_LEVEL) as gz, io.TextIOWrapper(gz, encoding="utf-8") as f:
            f.write(json.dumps({"kind": "header", **header, "health_present": bool(run.health.present)}, allow_nan=False) + "\n")
            for i in range(len(run.tick_t)):
                f.write(json.dumps(_tick(run, i), allow_nan=False) + "\n")
            for line in itertools.chain(_frames(run), _health(run), _sent(sent), _logs(events), (end,)):
                f.write(json.dumps(line, allow_nan=False) + "\n")

    durable.write_file(path, body, exclusive=True)  # the commit is an atomic create: FileExistsError when <path> is there
    return path
