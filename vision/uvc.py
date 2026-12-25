"""Manual exposure and gain for the board camera on macOS: UVC control requests through uvc-util (jtfrey/uvc-util, MIT, IOKit; the system's UVC driver has the interface, so a
program sends the requests through IOKit).

OpenCV's AVFoundation backend neither sets nor reads a UVC camera's exposure (felix's camd has run on the camera's own auto exposure: the picture's brightness compresses and
adapts, and nothing the host measures of the lamp or the ball's contrast is then the scene's alone). camd (vision/camd.py `--exposure-ms`, `--gain`) calls `apply` after each open
and reports what the camera answers when read back (`/status` `camera_params`): the camera's parameters are camd's, and anything that wants them (a recorder
source declaration) reads them there, not from here.

The order is the camera's: auto-exposure-mode to 1 (manual exposure and iris) first, then the exposure time (a write while an auto mode is on stalls: 0xe000404f), then the gain.
The exposure time is in the UVC unit of 100 us. A value the camera does not take back as written (it clamps to its own range) is an error: a camera on other numbers than asked is not a
fixed exposure. The binary is `$SP2_UVC_UTIL`, else `uvc-util` on PATH, else ~/.local/bin/uvc-util; deploy/install-uvc-util.sh builds it at a pinned commit.
Measured on felix's DECXIN (2026-12-13): exposure-time-abs 1..10000 (default 156), gain 0..255 (default 110), auto-exposure-mode default 8; manual mode 1 was taken and read
back; an exposure write in mode 8 was refused ("unable to write"), so the order above is the camera's, not a style."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hwc.ops.jsonlog import event

from hw.beat import Beat

DECXIN = "0x1bcf:0x2d4f"  # the board camera (idVendor 7119, idProduct 11599 in ioreg): uvc-util's -V selector
UNIT_S = 1e-4  # exposure-time-abs: the UVC unit, 100 us
MANUAL = 1  # auto-exposure-mode: a bitmask, 1 = manual exposure time and iris
FAST_FPS = 100.0  # a stream asked for at this rate or more is looked at before anybody gets it (`in_bunches`)
LOOK_S = 0.2  # s it is looked at: three beats of the fault
HOLE = 3.0  # frame times between two frames: a hole. The fault has one of 45 ms in every 64 (5.4 frame times); one alone is a late frame
REOPENS = 2  # an opening takes 0.9 s on felix, 1.1 s with its look: three stay well within the 5 s a subscriber waits (vision/remote.py SUBSCRIBE_S)
_LOG = logging.getLogger("vision.camd")  # (the daemon's log name)
TIMEOUT_S = 5.0  # also the bound on uvc-util's one known hang: its descriptor walk (UVCController.m:887-915 at the pinned commit) never ends on a device that reports bLength=0 (full source read 2026-12-13: no other finding)


class UvcError(RuntimeError):
    pass


def binary() -> str:
    for cand in (
        os.environ.get("SP2_UVC_UTIL"),
        shutil.which("uvc-util"),
        str(Path.home() / ".local" / "bin" / "uvc-util"),
    ):
        if cand and os.access(cand, os.X_OK):
            return cand
    raise UvcError(
        "no uvc-util (build jtfrey/uvc-util into ~/.local/bin, or set SP2_UVC_UTIL): the camera's exposure cannot be set from macOS without it"
    )


def _run(device: str, *args: str) -> str:
    try:
        done = subprocess.run(
            [binary(), "-V", device, *args], capture_output=True, text=True, timeout=TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired as e:
        raise UvcError(f"uvc-util {' '.join(args)}: no answer in {TIMEOUT_S:g} s") from e
    if done.returncode != 0:
        raise UvcError(f"uvc-util {' '.join(args)}: exit {done.returncode}: {(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()


def _get(device: str, control: str) -> float:
    out = _run(device, "-o", control)
    try:
        return float(out.split()[-1])
    except (ValueError, IndexError) as e:
        raise UvcError(f"uvc-util -o {control}: not a number: {out!r}") from e


def read(device: str = DECXIN) -> dict[str, Any]:
    """What the camera answers now: {auto_exposure_mode, exposure_ms, gain}."""
    return {
        "auto_exposure_mode": int(_get(device, "auto-exposure-mode")),
        "exposure_ms": round(_get(device, "exposure-time-abs") * UNIT_S * 1e3, 3),
        "gain": _get(device, "gain"),
    }


def apply(exposure_ms: float | None, gain: float | None, device: str = DECXIN) -> dict[str, Any]:
    """Set the manual exposure and gain asked for (None: leave it), read it back, refuse a camera that did not take them; returns what was read."""
    if exposure_ms is None and gain is None:
        raise ValueError("apply: nothing asked (exposure_ms and gain are both None)")
    if exposure_ms is not None:
        if not exposure_ms > 0:
            raise ValueError(f"exposure_ms {exposure_ms!r}: > 0")
        _run(device, "-s", f"auto-exposure-mode={MANUAL}")
        _run(device, "-s", f"exposure-time-abs={round(exposure_ms * 1e-3 / UNIT_S)}")
    if gain is not None:
        _run(device, "-s", f"gain={gain:g}")
    got = read(device)
    if exposure_ms is not None and (
        got["auto_exposure_mode"] != MANUAL or abs(got["exposure_ms"] - exposure_ms) > 0.5 * UNIT_S * 1e3 + 1e-9
    ):
        raise UvcError(
            f"the camera did not take the exposure: asked manual {exposure_ms:g} ms, it says mode {got['auto_exposure_mode']}, {got['exposure_ms']:g} ms"
        )
    if gain is not None and abs(got["gain"] - gain) > 0.5:
        raise UvcError(f"the camera did not take the gain: asked {gain:g}, it says {got['gain']:g}")
    return {**got, "source": "uvc-util", "device": device}


def in_bunches(src: Any, fps: float) -> bool:
    """Whether the frames of the opened camera come in bunches, a hole of 45 ms every 64 ms for as long as the stream lasts (#1999). OpenCV starts the
    stream at the camera's own 25 frames a second and changes the rate as it runs; now and then macOS's driver keeps one of the old rate's USB transfers
    (40 ms long) in the round of the new ones (8 ms), and nothing arrives while it fills. Only a new opening ends it."""
    first = last = src.read(lambda: False).t_recv
    holes = 0
    while last < first + LOOK_S:
        t = src.read(lambda: False).t_recv
        holes += t - last > HOLE / fps
        last = t
    return holes >= 2


def _even(src: Any, fps: float) -> Any:
    src.beat = Beat(fps)
    return src


def open_source(
    open_camera: Callable[[float | None, float], Any], exposure_ms: float | None, gain: float | None, fps: float
) -> Any:
    """The camera from `open_camera(exposure_ms, fps)` with the exposure and gain asked for. Off macOS the exposure goes through the opener (V4L2 takes it; gain is not offered
    there and asking for it is an error); on macOS the opener gets None and the requests go through uvc-util after the open, the camera's answer kept in `src.info['uvc']`.
    The device is `$SP2_UVC_ID` (vendor:product), else the DECXIN. There a fast stream whose frames come in bunches is closed and opened again, REOPENS times at most
    (`src.info['reopened']`: how many it took); after that the camera is used as it is, and the log says so. From here on its frames' times are even (hw/beat.py)."""
    if sys.platform != "darwin":
        if gain is not None:
            raise UvcError("--gain: only through uvc-util on macOS")
        return _even(open_camera(exposure_ms, fps), fps)
    reopened = 0
    while True:
        src = open_camera(None, fps)
        if exposure_ms is not None or gain is not None:
            src.info["uvc"] = apply(exposure_ms, gain, os.environ.get("SP2_UVC_ID", DECXIN))
        if fps < FAST_FPS:
            return _even(src, fps)
        src.info["reopened"] = reopened
        if not in_bunches(src, fps):
            return _even(src, fps)
        what = f"the camera's frames come in bunches (macOS's USB driver, #1999; opening {reopened + 1})"
        if reopened == REOPENS:
            event(_LOG, logging.WARNING, "camera_bunched", f"{what}: used as it is, with holes of about 45 ms")
            return _even(src, fps)
        event(_LOG, logging.INFO, "camera_reopened", f"{what}: closed and opened again")
        src.close()
        reopened += 1
