"""Who holds a single-owner device: `<state>/run/<name>.owner`, a JSON note {pid, label, device, since, started, token, git}.

Two devices have one: the G474's serial port (`SERIAL`; the lock itself is the port's, pyserial `exclusive=True` in
host/link/linkio.py SerialTransport, the note only names the holder so the loser says who won) and the board camera (vision/camowner.py,
written by camd). A second opener refuses before it opens the device. A note whose process is dead (or unreadable) is no owner: a
crash leaves nothing held. A pid reused by another process is dead too: the note records the holder's start time (`started`), and a
process that does not start when the note says is not its holder (`alive`). `token` names one claim: a release removes the note only when
the token matches, so an older claim from this same process cannot remove a newer one's note. A process removes only its own note.
stdlib plus psutil (already a project dependency; the bench and lab tools import this module)."""

from __future__ import annotations

import json
import math
import os
import subprocess
import time
import uuid
from pathlib import Path

import psutil

from . import durable, paths

START_TOLERANCE = 1.0  # s: a process's start time as psutil reports it is compared to the note's, within this


class Owned(RuntimeError):
    """Another live process holds the device (its describe() in the message)."""


def alive(note: dict) -> bool:
    """Whether the process a note names is still the one that wrote it: the pid is a positive integer, the process exists, and, when the
    note records its `started` (the process's start time), the process still starts at that time (within START_TOLERANCE). A pid reused by a
    later process starts at another time, so it is dead. No wall clock is compared (a clock step leaves a process's start time as it was). A
    note without `started` is judged by its pid alone. A note this cannot interpret (missing or malformed fields) is no live owner: False,
    as an unreadable note is (Note.read). A process whose start time psutil cannot read (another user's) counts as alive."""
    try:
        pid = note["pid"]
        if type(pid) is not int or pid <= 0:
            return False
        started = note.get("started")
        if started is not None:
            if isinstance(started, bool) or not isinstance(started, (int, float)) or not math.isfinite(started):
                return False
            started = float(started)
    except (KeyError, TypeError, AttributeError):
        return False
    try:
        start = psutil.Process(pid).create_time()
    except (psutil.NoSuchProcess, OverflowError):  # (no such process; a pid no OS can hold)
        return False
    except psutil.Error:  # (access denied: alive, its start time not ours to read)
        return True
    return started is None or abs(start - started) <= START_TOLERANCE


def _git() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=paths.ROOT, capture_output=True, text=True, timeout=2).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


LSOF_TTL = 30.0  # s: one lsof (it scans every process: ~0.2 s of CPU) answers the retries of a busy port for this long
_lsof_seen: dict[str, tuple[float, list[tuple[int, str]]]] = {}


def _lsof(device: str) -> list[tuple[int, str]]:
    """(pid, command) of the other processes that have `device` open, by lsof (names only: no environment, no arguments); [] when there are none or
    lsof cannot say (absent, a timeout). Kept for LSOF_TTL (a relink that finds the port busy asks every second)."""
    now = time.monotonic()
    if (hit := _lsof_seen.get(device)) is not None and now - hit[0] < LSOF_TTL:
        return hit[1]
    found = _lsof_run(device)
    _lsof_seen[device] = (now, found)
    return found


def _lsof_run(device: str) -> list[tuple[int, str]]:
    try:
        out = subprocess.run(["lsof", "-Fpc", "--", device], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found: list[tuple[int, str]] = []
    for line in out.splitlines():
        if line[:1] == "p" and line[1:].isdigit():
            found.append((int(line[1:]), ""))
        elif line[:1] == "c" and found and not found[-1][1]:
            found[-1] = (found[-1][0], line[1:])
    return [f for f in found if f[0] != os.getpid()]


def holder(device: str) -> str:
    """Who holds `device`, for the loser of an open that found it locked: the note's holder when it is another process; when the note is this
    process's own claim (host.server takes it just before the open, host/cal/calstore.py claim_serial, so it says nothing of who holds the lock)
    or there is none, the other process that has the device open (lsof), or "another process (unknown)"."""
    n = read()
    if n is not None and int(n["pid"]) != os.getpid():
        return describe(n)
    others = _lsof(device)
    if others:
        return "held by another process: " + ", ".join(f"{c or '?'} pid {p}" for p, c in others)
    return "held by another process (not found)"


class Unreadable(RuntimeError):
    """The note file exists but cannot be read or parsed, so no owner can be judged from it (its message names the path)."""


class Note:
    def __init__(self, name: str, thing: str):
        self.name, self.thing = name, thing  # thing: how a refusal names the device ("the serial port")

    def path(self) -> Path:
        return paths.run_dir() / f"{self.name}.owner"

    def read_strict(self) -> dict | None:
        """The live owner's note: None when there is no note file, or its process is gone or reused. Unreadable when the file exists and cannot
        be read or parsed: a truncated note may still name a live holder, so the caller decides, and never reads it as no owner."""
        try:
            text = self.path().read_text()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:
            raise Unreadable(f"the note {self.path()} cannot be read ({type(e).__name__})") from None
        try:
            note = json.loads(text)
            int(note["pid"])
        except (ValueError, KeyError, TypeError) as e:
            raise Unreadable(f"the note {self.path()} is not a note ({type(e).__name__})") from None
        return note if alive(note) else None

    def read(self) -> dict | None:
        """The live owner's note, or None (no file, unreadable, or its process is gone)."""
        try:
            return self.read_strict()
        except Unreadable:
            return None

    def describe(self, note: dict | None = None) -> str:
        n = self.read() if note is None else note
        if n is None:
            return "no owner on record"
        since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(n.get("since", 0)))
        return f"held by {n.get('label')} pid {n.get('pid')} since {since}"

    def draft(self, device: str, label: str) -> dict:
        """The note this process would write. Its git sha (a subprocess, up to 2 s) is read here: a caller holding a lock takes this first.
        The start time is this process's own (read now, not cached: a forked child is its own process)."""
        return {
            "pid": os.getpid(),
            "label": label,
            "device": device,
            "since": time.time(),
            "started": psutil.Process().create_time(),
            "token": uuid.uuid4().hex,
            "git": _git(),
        }

    def claim(self, device: str, label: str, draft: dict | None = None) -> None:
        """This process holds `device` now (Owned when another live process does). `draft`: the note from draft() (taken before the caller's
        lock), else made here. Written whole (a rename): never half a note; a failed write leaves no temporary file."""
        n = self.read()
        if n is not None and int(n["pid"]) != os.getpid():
            raise Owned(f"{device}: {self.describe(n)}")
        p = self.path()
        p.parent.mkdir(parents=True, exist_ok=True)
        durable.replace_file(
            p, json.dumps(draft if draft is not None else self.draft(device, label)).encode(), fullsync=False
        )  # (a liveness note: atomic through the one writer, not flushed)

    def release(self, token: str | None = None) -> None:
        """The note goes, if it is this process's own and, given `token`, that claim's. Another's is never removed."""
        try:
            n = json.loads(self.path().read_text())
            if int(n["pid"]) != os.getpid() or (token is not None and n.get("token") != token):
                return
            self.path().unlink()
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def refuse_if_owned(self, what: str, instead: str, device: str | None = None) -> None:
        """A second opener's gate: SystemExit naming the owner when another live process holds the device (`device`: only when it
        is that one; None: any)."""
        n = self.read()
        if n is not None and int(n["pid"]) != os.getpid() and device in (None, n.get("device")):
            raise SystemExit(f"{what}: {self.thing} owned by {n.get('label')} pid {n.get('pid')} ({self.describe(n)}): {instead}")


SERIAL = Note("serial", "the serial port is")
path, read, describe, draft, claim, release, refuse_if_owned = (
    SERIAL.path,
    SERIAL.read,
    SERIAL.describe,
    SERIAL.draft,
    SERIAL.claim,
    SERIAL.release,
    SERIAL.refuse_if_owned,
)
