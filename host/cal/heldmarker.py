"""The hub's marker beside a calibration file while it holds the serial port (host/cal/calstore.py CalStore.held_path, claim_serial): what
it says (`parse`) and whether a write from this process is allowed past it (`check`). Split from host/cal/calstore.py, which turns a `Held`
into its Conflict(`held`) and runs the check under its lock."""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

from core import owner


class Held(Exception):
    """A write refused by the marker: the message names the path and the holder (`by`, when known)."""

    def __init__(self, msg: str, by: str | None = None):
        super().__init__(msg)
        self.by = by


def hub_job_pid() -> int | None:
    """The hub that started this process (caljobs.Job.start sets SP2_CAL_HUB to the hub's pid); None when unset or not a pid."""
    try:
        return int(os.environ["SP2_CAL_HUB"])
    except (KeyError, ValueError):
        return None


def parse(raw: str) -> dict:
    """The marker's note, validated: an object with a positive integer pid, a token, and a `started` that is a finite number when present.
    ValueError otherwise (`check` names the reason)."""
    note = json.loads(raw)
    if not isinstance(note, dict):
        raise ValueError("not an object")
    pid = note.get("pid")
    if type(pid) is not int or pid <= 0:
        raise ValueError("pid is not a positive integer")
    if not isinstance(note.get("token"), str) or not note["token"]:
        raise ValueError("no token")
    started = note.get("started")
    if started is not None and (
        isinstance(started, bool) or not isinstance(started, (int, float)) or not math.isfinite(started)
    ):
        raise ValueError("started is not a number")
    return note


def check(p: Path) -> None:
    """Run under the store's lock, before anything is read or written. A hub holding the serial port has this calibration in memory (its
    marker `p` beside the file), so a write to it from another live process would leave it stale. Allowed: no marker; a valid marker whose
    process is gone or reused (owner.alive: a crashed hub); the marker's pid is this process (the hub's own writes); the marker's pid is
    SP2_CAL_HUB (a job the hub started). A corrupt or unreadable marker is cleared when the serial note names no live holder (it is then
    stale: the note and the marker are written only under this lock, the note first on claim and last on release, both by tmp+replace),
    and refuses (Held), naming the path and the holder, when it does. An unreadable serial note refuses too (it may name a live holder),
    naming its path. Other files have no marker and are not the hub's."""
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    except (OSError, UnicodeDecodeError) as e:
        raw, why = None, f"cannot be read ({type(e).__name__})"
    else:
        try:
            n = parse(raw)
        except ValueError as e:
            why = f"is corrupt ({e})"
        else:
            pid = n["pid"]
            if pid in (os.getpid(), hub_job_pid()) or not owner.alive(n):
                return
            raise Held(
                f"calibration write refused: the serial port is held by {n.get('label')} pid {pid}: the hub has this calibration "
                "in memory; write through the hub's calrun verbs, or stop the hub first",
                str(n.get("label")),
            )
    try:
        live = (
            owner.SERIAL.read_strict()
        )  # (the serial note: None when there is none, or its process is gone or reused)
    except owner.Unreadable as e:  # a note that cannot be read may name a live holder: refuse, and the marker stays
        raise Held(
            f"calibration write refused: the hub marker {p} {why}, and {e}: remove the marker once the serial port's holder is known"
        ) from None
    if live is not None:
        raise Held(
            f"calibration write refused: the hub marker {p} {why}, and the serial port is held by {live.get('label')} pid "
            f"{live.get('pid')}: remove the marker once that hub is stopped",
            str(live.get("label")),
        )
    p.unlink(missing_ok=True)
    sys.stderr.write(f"calstore: removed the stale hub marker {p} ({why}): {(raw or '')[:200]!r}\n")
