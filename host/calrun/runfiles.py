"""The calibration recordings' folder and writer, shared by the recorders (host/calrun/calrecord.py) and the homing recording
(host/calrun/calhoming.py): where ident's analysers look for a file, the session of a live machine, and the refusal when there is no camera."""

from __future__ import annotations

import json
from pathlib import Path

from core import durable, paths

RUNS = "runs"  # the folder under the calibration file's directory (ident/ctx.py Ctx.runs)


def runs_dir() -> Path:
    """<calibration dir>/runs: where ident's analysers look (ident/ctx.py)."""
    return paths.calibration_path().parent / RUNS


def session_of(live):
    return live.session


def write_run(name: str, doc: dict) -> Path:
    d = runs_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    durable.replace_file(
        p, json.dumps(doc).encode()
    )  # a run the identification reads back: evidence, written whole through the one writer
    return p


def need_camera(live) -> None:
    """A marker recording needs the session's camera: refused (ValueError) when the session has none."""
    if live.session is None or live.session.runner is None or live.session.runner.sensor is None:
        raise ValueError(
            "no camera on the session: a marker recording needs the marker camera (the emulator's: camera emu-marks)"
        )
