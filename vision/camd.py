"""camd's entry point: `uv run --frozen python -m vision.camd` (deploy/hooks/launch.sh names this module). The daemon
core is vision/camd_core.py (Camd and its errors, one class identity for the faces that catch them); this module wires
that core to the camera and starts its HTTP (vision/camd_http.py) and socket (vision/camd_uds.py) faces. Start it once
from Terminal.app on felix (macOS gives the camera only to a process a person allowed: click Allow), leave it open.

The core's public names are re-exported here because callers outside this module's reach name vision.camd for them
(the entry-point name deploy and docs pin); new code imports vision.camd_core."""

from __future__ import annotations

import argparse
import logging
import threading
import time

import cv2
from hwc.ops.jsonlog import configure, event

from core import paths

from . import camowner, uvc
from .camd_core import (
    BIND,
    DET_KEEP,
    EXIT_DEAD,
    GRAB_IDLE_S,
    IDLE_S,
    MAX_FPS,
    OUT,
    PNG_QUEUE,
    PORT,
    PROBE_S,
    WAIT_MAX,
    BadRequest,
    Busy,
    Camd,
    Unavailable,
    frame_age_bound,
    frame_age_summary,
    gray,
)
from .camd_modes import CALIBRATION_EXPOSURE_MS, CALIBRATION_PROFILE, PROFILES
from .camopen import open_camera_quiet, wait_for_camera
from .plate import SQUARE, plate_target

__all__ = [
    "BIND",
    "DET_KEEP",
    "EXIT_DEAD",
    "GRAB_IDLE_S",
    "IDLE_S",
    "MAX_FPS",
    "OUT",
    "PNG_QUEUE",
    "PORT",
    "PROBE_S",
    "WAIT_MAX",
    "BadRequest",
    "Busy",
    "Camd",
    "Unavailable",
    "frame_age_bound",
    "frame_age_summary",
    "gray",
    "main",
    "profile_uvc",
]

_LOG = logging.getLogger("vision.camd")


def profile_uvc(
    args: argparse.Namespace,
) -> tuple[dict[str, float | None], dict[str, float | None]]:
    """Per-profile (exposure_ms, gain) maps for board and ball, falling back to --exposure-ms / --gain."""
    exposures = {
        "board": args.board_exposure_ms if args.board_exposure_ms is not None else args.exposure_ms,
        "ball": args.ball_exposure_ms if args.ball_exposure_ms is not None else args.exposure_ms,
    }
    gains = {
        "board": args.board_gain if args.board_gain is not None else args.gain,
        "ball": args.ball_gain if args.ball_gain is not None else args.gain,
    }
    return exposures, gains


def main() -> None:
    ap = argparse.ArgumentParser(description="The board camera's daemon (vision/camd.py).")
    ap.add_argument("--bind", default=BIND)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument(
        "--exposure-ms",
        type=float,
        default=None,
        help="manual exposure (still frames tolerate auto); macOS: uvc-util (vision/uvc.py)",
    )
    ap.add_argument("--gain", type=float, default=None, help="manual gain in the camera's units (macOS, uvc-util only)")
    ap.add_argument(
        "--ball-exposure-ms",
        type=float,
        default=None,
        help="manual exposure for the ball profile (overrides --exposure-ms)",
    )
    ap.add_argument(
        "--ball-gain",
        type=float,
        default=None,
        help="manual gain for the ball profile (overrides --gain)",
    )
    ap.add_argument(
        "--board-exposure-ms",
        type=float,
        default=None,
        help="manual exposure for the board profile (overrides --exposure-ms)",
    )
    ap.add_argument(
        "--board-gain",
        type=float,
        default=None,
        help="manual gain for the board profile (overrides --gain)",
    )
    ap.add_argument("--square", type=float, default=SQUARE, help="the print's measured square, mm")
    ap.add_argument("--max-fps", type=float, default=MAX_FPS, help="frames detected per second (the rest are dropped)")
    ap.add_argument("--cam-fps", type=float, default=PROFILES["board"]["fps"], help="the board profile's camera rate")
    ap.add_argument("--ball-fps", type=float, default=PROFILES["ball"]["fps"], help="the ball profile's camera rate")
    a = ap.parse_args()
    configure()  # the log lines are JSON on stderr (launchd's .err.log, camd.command's camd.err.log): a fatal line says why it died
    cv2.setNumThreads(1)  # no bursts across felix's cores next to the host
    rates = {"board": a.cam_fps, "ball": a.ball_fps}
    exposures, gains = profile_uvc(a)
    rates[CALIBRATION_PROFILE] = rates["board"]
    exposures[CALIBRATION_PROFILE] = CALIBRATION_EXPOSURE_MS
    gains[CALIBRATION_PROFILE] = gains["board"]
    camd = wait_for_camera(
        lambda: Camd(
            lambda p: uvc.open_source(
                open_camera_quiet,
                exposures[p],
                gains[p],
                rates[p],
            ),
            plate_target(a.square),
            a.max_fps,
        )
    )
    print(
        f"camd: {camd.src.info['size']} {camd.src.info['fourcc']} {camd.src.info['fps']:g} fps; http://{a.bind}:{a.port}/status",
        flush=True,
    )

    if why := paths.wrong_release():
        event(_LOG, logging.ERROR, "wrong_release", why)

    def watch() -> None:  # the process ends when the camera died: launchd restarts it
        while True:
            time.sleep(0.2)
            if camd.exit:
                camowner.leave(camd.exit)

    threading.Thread(target=watch, daemon=True, name="watch").start()
    from .camd_http import serve  # lazy: the entry starts its faces only when it runs
    from .camd_uds import start as uds_start  # lazy: the entry starts its faces only when it runs

    camowner.claim(camd.src.info["source"])  # the camera is camd's: usb:<i> openers refuse (vision/camowner.py)
    uds_start(camd)
    serve(camd, a.bind, a.port)


if __name__ == "__main__":
    # `python -m vision.camd` runs this file as __main__; the faces catch vision.camd_core's errors, so run the
    # imported module's main (a second copy of the classes once made every 400/503 a dropped connection, #1747).
    from vision.camd import main as _main

    _main()
