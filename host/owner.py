"""Who holds the G474's serial port (04 P1.9, 13 §A3): `<state>/run/serial.owner`, a JSON note {pid, label, device, since, git}.

The lock itself is the port's (host/linkio.py SerialTransport: pyserial `exclusive=True`, bench/bridge.py likewise); this note only
names the holder, so the process that loses says who won, and a bench tool refuses before it opens the port at all. A note whose pid
is dead (or unreadable) is no owner: a crash leaves nothing locked. stdlib only (the bench tools import it)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from . import paths


class Owned(RuntimeError):
    """Another live process holds the port (its describe() in the message)."""


def path() -> Path:
    return paths.run_dir() / "serial.owner"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # alive, another user's
        return True
    return True


def read() -> dict | None:
    """The live owner's note, or None (no file, unreadable, or its pid is gone)."""
    try:
        note = json.loads(path().read_text())
        pid = int(note["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return note if _alive(pid) else None


def _git() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=paths.ROOT, capture_output=True, text=True,
                              timeout=2).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def describe(note: dict | None = None) -> str:
    n = read() if note is None else note
    if n is None:
        return "no owner on record"
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(n.get("since", 0)))
    return f"held by {n.get('label')} pid {n.get('pid')} since {since}"


def claim(device: str, label: str) -> None:
    """This process holds `device` now (Owned when another live process does). Written whole (a rename): never half a note."""
    n = read()
    if n is not None and int(n["pid"]) != os.getpid():
        raise Owned(f"{device}: {describe(n)}")
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}")
    tmp.write_text(json.dumps({"pid": os.getpid(), "label": label, "device": device, "since": time.time(), "git": _git()}))
    os.replace(tmp, p)


def release() -> None:
    """The note goes, if it is this process's (another's is never removed)."""
    try:
        if int(json.loads(path().read_text())["pid"]) == os.getpid():
            path().unlink()
    except (OSError, ValueError, KeyError, TypeError):
        pass


def refuse_if_owned(what: str, instead: str, device: str | None = None) -> None:
    """A second opener's gate (bench tools): SystemExit naming the owner when another live process holds the port (`device`: only
    when it is that port; None: any, the bench has one G474 whichever image it runs)."""
    n = read()
    if n is not None and int(n["pid"]) != os.getpid() and device in (None, n.get("device")):
        raise SystemExit(f"{what}: the serial port is owned by {n.get('label')} pid {n.get('pid')} ({describe(n)}): {instead}")
