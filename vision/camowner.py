"""Who holds the board camera (13 §A9, 00-R11): `<state>/run/camera.owner`, a JSON note {pid, label, device, since}, written by camd
at start and removed at exit. A second opener of `usb:<i>` (vision/cli.open_source: the host, snap, latency) refuses while the note's
pid is alive, naming the owner; a dead pid is no owner (a crash leaves nothing held). The serial port's twin is host/owner.py.
stdlib only (the lab tools import it)."""

from __future__ import annotations

import atexit
import json
import os
import time
from pathlib import Path

from host import paths


def path() -> Path:
    return paths.run_dir() / "camera.owner"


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


def claim(device: str, label: str = "camd") -> None:
    """This process holds the camera now (removed at exit). Written whole (a rename): never half a note."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}")
    tmp.write_text(json.dumps({"pid": os.getpid(), "label": label, "device": device, "since": time.time()}))
    os.replace(tmp, p)
    atexit.register(release)


def leave(code: int) -> None:
    """The exit that skips atexit (os._exit, the camera died): the note goes first."""
    release()
    os._exit(code)


def release() -> None:
    """The note goes, if it is this process's (another's is never removed)."""
    try:
        if int(json.loads(path().read_text())["pid"]) == os.getpid():
            path().unlink()
    except (OSError, ValueError, KeyError, TypeError):
        pass


def refuse_if_owned(what: str, instead: str) -> None:
    """SystemExit naming the owner when another live process holds the camera (a usb opener's gate)."""
    n = read()
    if n is not None and int(n["pid"]) != os.getpid():
        raise SystemExit(f"{what}: camera owned by {n.get('label')} pid {n['pid']}: {instead}")
