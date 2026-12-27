"""Opening camd's camera: the first one that gives 1280 x 960, and
waiting for one that is not there yet. Split from vision/camd.py (the daemon) for its 500 lines.

On macOS the frames come through our own AVFoundation session on a QoS queue (vision/avsource.py, #2149); elsewhere, and with
`SP2_CAMERA_BACKEND=opencv` set on macOS, through OpenCV (`UsbSource`). That setting is the way back if the AVFoundation capture
fails on a camera."""

from __future__ import annotations

import contextlib
import logging
import os
import sys
import time
from collections.abc import Callable
from typing import TypeVar

from hwc.ops.jsonlog import (
    event,
)  # (hwc, not host: vision sits below host in the layers, pyproject [tool.importlinter])

from .avsource import AvSource
from .source import CameraError, Source, UsbSource

T = TypeVar("T")
CAMERA_RETRY_S = 5.0  # s between tries while no camera is there: a waiting state, not an exit (#527)
_LOG = logging.getLogger("vision.camd")  # (the daemon's log name: its camera_wait lines keep it)


@contextlib.contextmanager
def stderr_quiet():
    """fd 2 to /dev/null for the block: OpenCV prints its failed-open lines to the C-level stderr, which redirect_stderr does not reach."""
    sys.stderr.flush()
    saved = os.dup(2)
    with open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 2)
    try:
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)


def open_camera_quiet(exposure_ms: float | None, fps: float = 30.0) -> Source:
    """open_camera with OpenCV's per-try stderr lines silenced: a camera that is not there is retried every CAMERA_RETRY_S, and the
    reasons are said once, by wait_for_camera (the CameraError text)."""
    with stderr_quiet():
        return open_camera(exposure_ms, fps)


def wait_for_camera(make: Callable[[], T], retry_s: float = CAMERA_RETRY_S) -> T:
    """The first Camd whose camera opens. A missing camera (CameraError from its open) is a waiting state, not an exit: camd stays up and
    tries again every `retry_s`. One line says the wait began (with the reasons) and one that it ended; the tries in between log nothing.
    Before this, the exit was a crash every 10 s with a traceback each time (#527-#531)."""
    began = None
    while True:
        try:
            return _found(make, began)
        except CameraError as e:
            if began is None:
                began = time.monotonic()
                event(_LOG, logging.WARNING, "camera_wait", f"no camera, waiting (a retry every {retry_s:g} s): {e}")
            time.sleep(retry_s)


def _found(make: Callable[[], T], began: float | None) -> T:
    camd = make()
    if began is not None:
        event(_LOG, logging.INFO, "camera_found", f"camera found after {time.monotonic() - began:.0f} s")
    return camd


def open_camera(exposure_ms: float | None, fps: float = 30.0) -> Source:
    """The first camera that gives 1280 × 960 MJPG (the DECXIN; felix's own FaceTime camera does not), asked for `fps`. Frames are
    decoded only when wanted (Camd._want): decoding every grabbed frame cost 1.3 cores at 120 fps on felix (2026-11-28), and the USB
    hub is shared with the G474."""

    def via_av(i: int) -> Source:
        return AvSource(i, fps=fps, exposure_ms=exposure_ms)

    def via_usb(i: int) -> Source:
        return UsbSource(i, fps=fps, exposure_ms=exposure_ms)

    make = via_av if sys.platform == "darwin" and os.environ.get("SP2_CAMERA_BACKEND") != "opencv" else via_usb
    errs = []
    for i in range(4):
        try:
            return make(i)
        except CameraError as e:
            errs.append(f"{i}: {e}")
    raise CameraError("no 1280x960 camera (is it plugged into felix, and was Allow clicked?): " + "; ".join(errs))
