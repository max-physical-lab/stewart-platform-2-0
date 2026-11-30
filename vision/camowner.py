"""Who holds the board camera: core/owner.py's note as `<state>/run/camera.owner`, written by camd at start and removed at exit. A
second opener of `usb:<i>` (vision/cli.open_source: the host, snap, latency) refuses while the note's pid is alive, naming the owner."""

from __future__ import annotations

import atexit
import os

from core.owner import Note

CAMERA = Note("camera", "camera")
read, release, refuse_if_owned = CAMERA.read, CAMERA.release, CAMERA.refuse_if_owned


def claim(device: str, label: str = "camd") -> None:
    """This process holds the camera now (removed at exit)."""
    CAMERA.claim(device, label)
    atexit.register(release)


def leave(code: int) -> None:
    """The exit that skips atexit (os._exit, the camera died): the note goes first."""
    release()
    os._exit(code)
