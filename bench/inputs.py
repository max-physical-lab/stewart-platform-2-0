"""The rig and the camera a tape's run had (#1006): the record's own (host/tapes/pins.py), or a file given for every tape (a what-if, or a
record from before its inputs were kept). The offline readers of a tape's ball take them here: bench.ballrun, bench.card, bench.ballreplay."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, NamedTuple

from host.rules.applied import Applied
from host.served.runbundle import tape_file
from host.tapes import tape
from host.tapes.pins import NotPinned, Record
from hw.camera import Camera


class Inputs(NamedTuple):
    file: Path
    rig: dict[str, Any]
    cam: Camera


def file_of(name: str) -> Path:
    """A tape file, or the tape of a record name of this state dir."""
    return Path(name) if Path(name).exists() else tape_file(name)


def add_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument(
        "--rig",
        type=Path,
        help="read every tape with this rig JSON (default: the one its run ran on, kept in the record)",
    )
    ap.add_argument(
        "--calib",
        type=Path,
        help="read every tape with this calibration file (default: the one its run used, kept in the record)",
    )


def of(name: str, rig: Path | None = None, calib: Path | None = None) -> Inputs:
    """The tape `name`'s file, rig and camera; a file given replaces the record's own. Exits naming what is missing when neither has it."""
    file = file_of(name)
    for given in (rig, calib):
        if given is not None and not given.is_file():
            raise SystemExit(f"{given}: no such file")
    record = Record.of(file, tape.header_of(str(file)))
    try:
        doc = json.loads(rig.read_bytes()) if rig is not None else record.rig()
        applied = Applied.load(calib) if calib is not None else Applied.of_store(record.calibration())
    except NotPinned as e:
        raise SystemExit(f"{e} (--rig FILE, --calib FILE)") from None
    return Inputs(file, doc, applied.camera(Camera(doc)))
