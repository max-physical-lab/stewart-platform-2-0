"""`--camera usb:<index> | video:<file> | camd[:<sock>]`: which real camera a host takes frames from (the simulated ones,
`none` and `emu`, are host/served/realsensor.py's).

    usb:<index>    the real UVC camera (vision/source.py UsbSource), through `VisionSensor`
    video:<file>   a recorded video played on its own clock (VideoSource), the same interface as the live camera
    camd[:<sock>]  camd's ball head over its socket (vision/remote.py RemoteSensor): detections, not frames; bright balls only

`parse` validates the string (a typo is an error at start-up, not at the first frame); `sensor` builds the
`VisionSensor` (usb, video) or the `RemoteSensor` (camd); `add_arguments`/`options` carry the camera's settings (all explicit: nothing is left to
the driver's default). A host that has no real camera calls neither.
"""

from __future__ import annotations

import argparse
from typing import Callable

import numpy as np

from hw.camera import Camera

from .detect import Detector, DetectorSpec
from . import camowner
from .remote import RemoteSensor
from .sensor import VisionSensor
from .source import Source, UsbSource, VideoSource
from core import paths

DEFAULTS = dict(
    width=1280, height=960, fps=120.0, fourcc="MJPG", exposure_ms=None, stamp_lag=0.0, polarity="bright", edge_bias=0.0, min_conf=0.5, d_min=8.0, d_max=260.0
)
GATE = (0.5, 1.4)  # of the ball's apparent diameter resting at home: from a throw about 10 cm up to the plate 40 mm low, and nothing in the room


def ball_gate(cam: Camera, radius_mm: float) -> dict:
    """The detector options of a ball of `radius_mm` seen by `cam`: apparent-diameter limits about its size resting on the plate at home,
    and either polarity (which side of its background a ball is on is the room's light, not the ball's)."""
    center = cam.center + np.array([0.0, 0.0, cam.plate_top + radius_mm])
    d = cam.diameter(center, np.eye(3), radius_mm)
    return dict(d_min=GATE[0] * d, d_max=GATE[1] * d, polarity="either")


def parse(spec: str) -> tuple[str, str]:
    """("usb" | "video" | "camd", argument)."""
    kind, _, arg = spec.partition(":")
    if kind == "usb" and arg.isdigit():
        return "usb", arg
    if kind == "video" and arg:
        return "video", arg
    if kind == "camd":
        return "camd", arg  # "": the default socket (run/camd.sock under the state dir)
    raise ValueError(f"camera {spec!r}: usb:<index> | video:<file> | camd[:<socket>]")


def add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--camera", default="usb:0", help="usb:<index> | video:<file> | camd[:<socket>]")
    ap.add_argument("--cam-size", default="1280x960", help="usb: WxH asked of the driver (an error if it answers otherwise)")
    ap.add_argument("--cam-fps", type=float, default=DEFAULTS["fps"])
    ap.add_argument("--cam-fourcc", default=DEFAULTS["fourcc"], help="usb: MJPG | YUY2 | GREY (the mode the camera offers 120 fps in)")
    ap.add_argument("--cam-exposure-ms", type=float, default=None, help="usb: manual exposure (else the camera's auto: never, for motion)")
    ap.add_argument("--stamp-lag", type=float, default=0.0, help="s: exposure -> the stamp, as ident.camlatency measured (0: uncompensated)")
    ap.add_argument("--polarity", default=DEFAULTS["polarity"], choices=("bright", "dark", "either"))
    ap.add_argument("--edge-bias", type=float, default=0.0, help="px per edge added to the fitted outline (bench-measured)")
    ap.add_argument("--min-conf", type=float, default=DEFAULTS["min_conf"])


def options(ns: argparse.Namespace) -> dict:
    w, _, h = ns.cam_size.partition("x")
    return dict(
        width=int(w),
        height=int(h),
        fps=ns.cam_fps,
        fourcc=ns.cam_fourcc,
        exposure_ms=ns.cam_exposure_ms,
        stamp_lag=ns.stamp_lag,
        polarity=ns.polarity,
        edge_bias=ns.edge_bias,
        min_conf=ns.min_conf,
    )


def open_source(spec: str, clock: Callable[[], float] | None = None, **o) -> Source:
    kind, arg = parse(spec)
    o = {**DEFAULTS, **o}
    if kind == "usb":
        camowner.refuse_if_owned(f"--camera {spec}", "use /api/camera/snap or the camd tap")
        return UsbSource(int(arg), o["width"], o["height"], o["fps"], o["fourcc"], o["exposure_ms"])
    if kind == "video":
        return VideoSource(arg, o["fps"] if o["fps"] != DEFAULTS["fps"] else None, pace="clock" if clock else "virtual", clock=clock)
    raise ValueError("camd is a socket, not a source (sensor() builds its RemoteSensor)")


def _spec(o: dict) -> DetectorSpec:
    return DetectorSpec(polarity=o["polarity"], edge_bias=o["edge_bias"], min_conf=o["min_conf"], d_min=o["d_min"], d_max=o["d_max"])


def sensor(spec: str, cam: Camera, clock: Callable[[], float] | None = None, decoys=None, px_map=None, **o) -> VisionSensor | RemoteSensor:
    """The `VisionSensor` for usb:/video:, the `RemoteSensor` for camd: `clock`: the host's (s), else the source's own. Options:
    `DEFAULTS`' keys. Decoys are the host's pose's business: the camd sensor has none. `px_map` (camd only, the host's camera):
    raw pixels -> the model's ideal pixels."""
    kind, arg = parse(spec)
    if kind == "camd":
        if decoys is not None:
            raise ValueError("camd: decoys need the host pose, which camd does not get; drop the decoys, or use a usb: or video: sensor for them")
        o = {**DEFAULTS, **o}
        return RemoteSensor(arg or str(paths.run_dir() / "camd.sock"), _spec(o), cam.f, cam.w, cam.h, stamp_lag=o["stamp_lag"], clock=clock, px_map=px_map)
    if px_map is not None:
        raise ValueError(f"{spec}: a pixel map is the camd sensor's")
    src = open_source(spec, clock, **o)
    o = {**DEFAULTS, **o}
    det = Detector(_spec(o), cam.f, (cam.cx, cam.cy))
    return VisionSensor(src, cam, det, clock=clock, stamp_lag=o["stamp_lag"], decoys=decoys)
