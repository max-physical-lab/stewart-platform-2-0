"""`--camera sim | usb:<index> | video:<file>`: which camera a host takes frames from.

    sim            the simulated `balance.sensor.Sensor` (the default; the host's code path is unchanged by this module)
    usb:<index>    the real UVC camera (vision/source.py UsbSource), through `VisionSensor`
    video:<file>   a recorded video played on its own clock (VideoSource), the same interface as the live camera

`parse` validates the string (a typo is an error at start-up, not at the first frame); `sensor` builds the
`VisionSensor` for the two real kinds; `add_arguments`/`options` carry the camera's settings (all explicit: nothing is left to
the driver's default). A host that has no real camera calls neither.
"""

from __future__ import annotations

import argparse
from typing import Callable

from balance.camera import Camera

from .detect import Detector, DetectorSpec
from . import camowner
from .sensor import VisionSensor
from .source import Source, UsbSource, VideoSource

DEFAULTS = dict(width=1280, height=960, fps=120.0, fourcc="MJPG", exposure_ms=None, stamp_lag=0.0, polarity="bright",
                edge_bias=0.0, min_conf=0.5)


def parse(spec: str) -> tuple[str, str]:
    """("sim" | "usb" | "video", argument)."""
    kind, _, arg = spec.partition(":")
    if kind == "sim" and not arg:
        return "sim", ""
    if kind == "usb" and arg.isdigit():
        return "usb", arg
    if kind == "video" and arg:
        return "video", arg
    raise ValueError(f"camera {spec!r}: sim | usb:<index> | video:<file>")


def add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--camera", default="sim", help="sim | usb:<index> | video:<file>")
    ap.add_argument("--cam-size", default="1280x960", help="usb: WxH asked of the driver (an error if it answers otherwise)")
    ap.add_argument("--cam-fps", type=float, default=DEFAULTS["fps"])
    ap.add_argument("--cam-fourcc", default=DEFAULTS["fourcc"], help="usb: MJPG | YUY2 | GREY (the mode the camera offers 120 fps in)")
    ap.add_argument("--cam-exposure-ms", type=float, default=None, help="usb: manual exposure (else the camera's auto: never, for motion)")
    ap.add_argument("--stamp-lag", type=float, default=0.0, help="s: exposure -> the stamp, as vision.latency measured (0: uncompensated)")
    ap.add_argument("--polarity", default=DEFAULTS["polarity"], choices=("bright", "dark", "either"))
    ap.add_argument("--edge-bias", type=float, default=0.0, help="px per edge added to the fitted outline (bench-measured)")
    ap.add_argument("--min-conf", type=float, default=DEFAULTS["min_conf"])


def options(ns: argparse.Namespace) -> dict:
    w, _, h = ns.cam_size.partition("x")
    return dict(width=int(w), height=int(h), fps=ns.cam_fps, fourcc=ns.cam_fourcc, exposure_ms=ns.cam_exposure_ms,
                stamp_lag=ns.stamp_lag, polarity=ns.polarity, edge_bias=ns.edge_bias, min_conf=ns.min_conf)


def open_source(spec: str, clock: Callable[[], float] | None = None, **o) -> Source:
    kind, arg = parse(spec)
    o = {**DEFAULTS, **o}
    if kind == "usb":
        camowner.refuse_if_owned(f"--camera {spec}", "use /api/camera/snap or the camd tap")
        return UsbSource(int(arg), o["width"], o["height"], o["fps"], o["fourcc"], o["exposure_ms"])
    if kind == "video":
        return VideoSource(arg, o["fps"] if o["fps"] != DEFAULTS["fps"] else None, pace="clock" if clock else "virtual", clock=clock)
    raise ValueError("sim has no source: use balance.sensor.Sensor")


def sensor(spec: str, cam: Camera, clock: Callable[[], float] | None = None, decoys=None, **o) -> VisionSensor:
    """The `VisionSensor` for usb:/video: `clock`: the host's (s), else the source's own. Options: `DEFAULTS`' keys."""
    src = open_source(spec, clock, **o)
    o = {**DEFAULTS, **o}
    det = Detector(DetectorSpec(polarity=o["polarity"], edge_bias=o["edge_bias"], min_conf=o["min_conf"]), cam.f,
                   (cam.w / 2, cam.h / 2))
    return VisionSensor(src, cam, det, clock=clock, stamp_lag=o["stamp_lag"], decoys=decoys)
