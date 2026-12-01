"""Who holds a single-owner device: `<state>/run/<name>.owner`, a JSON note {pid, label, device, since, git}.

Two devices have one: the G474's serial port (`SERIAL`, 04 P1.9, 13 §A3; the lock itself is the port's, pyserial `exclusive=True` in
host/link/linkio.py SerialTransport, the note only names the holder so the loser says who won) and the board camera (vision/camowner.py,
13 §A9, written by camd). A second opener refuses before it opens the device. A note whose pid is dead (or unreadable) is no owner: a
crash leaves nothing held. A process removes only its own note. stdlib only (the bench and lab tools import it)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from . import paths


class Owned(RuntimeError):
    """Another live process holds the device (its describe() in the message)."""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # alive, another user's
        return True
    return True


def _git() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=paths.ROOT, capture_output=True, text=True,
                              timeout=2).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


class Note:
    def __init__(self, name: str, thing: str):
        self.name, self.thing = name, thing  # thing: how a refusal names the device ("the serial port")

    def path(self) -> Path:
        return paths.run_dir() / f"{self.name}.owner"

    def read(self) -> dict | None:
        """The live owner's note, or None (no file, unreadable, or its pid is gone)."""
        try:
            note = json.loads(self.path().read_text())
            pid = int(note["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return note if _alive(pid) else None

    def describe(self, note: dict | None = None) -> str:
        n = self.read() if note is None else note
        if n is None:
            return "no owner on record"
        since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(n.get("since", 0)))
        return f"held by {n.get('label')} pid {n.get('pid')} since {since}"

    def draft(self, device: str, label: str) -> dict:
        """The note this process would write. Its git sha (a subprocess, up to 2 s) is read here: a caller holding a lock takes this first."""
        return {"pid": os.getpid(), "label": label, "device": device, "since": time.time(), "git": _git()}

    def claim(self, device: str, label: str, draft: dict | None = None) -> None:
        """This process holds `device` now (Owned when another live process does). `draft`: the note from draft() (taken before the caller's
        lock), else made here. Written whole (a rename): never half a note."""
        n = self.read()
        if n is not None and int(n["pid"]) != os.getpid():
            raise Owned(f"{device}: {self.describe(n)}")
        p = self.path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}")
        tmp.write_text(json.dumps(draft if draft is not None else self.draft(device, label)))
        os.replace(tmp, p)

    def release(self) -> None:
        """The note goes, if it is this process's (another's is never removed)."""
        try:
            if int(json.loads(self.path().read_text())["pid"]) == os.getpid():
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
path, read, describe, draft, claim, release, refuse_if_owned = (SERIAL.path, SERIAL.read, SERIAL.describe, SERIAL.draft, SERIAL.claim,
                                                               SERIAL.release, SERIAL.refuse_if_owned)
