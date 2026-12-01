"""The first look at a real camera: grab frames, run the detector, save what it saw (docs/hardware/camera.md "Bring-up").

lab (11 §2.O): a second camera opener. It runs only while camd is stopped: usb: is refused while camd holds the camera (vision/camowner.py).

    uv run python -m vision.snap --camera usb:0 --out "$(uv run python -m core.paths state)/vision/snap.jpg" [--frames 30] [--polarity either]
    uv run python -m vision.snap --camera video:clip.avi --out snap.jpg

Writes the last frame with the detected outline (green: center cross, fitted ellipse, d_px, confidence, track/acquire) and
prints the camera's negotiated mode and the sensor's report (stamp kind, fps, detection ms). It decides what only the real
image can: the ball's polarity (bright against the ceiling or dark), whether the printed markers or the glare read as balls,
and the exposure the driver actually runs. Look at the image before trusting a number (CLAUDE.md rule 4).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from plant.camera import Camera
from plant.plant import ASSETS

from . import cli
from .detect import Detection
from .sensor import VisionSensor


def annotate(gray: np.ndarray, det: Detection | None) -> np.ndarray:
    img = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    if det is None:
        cv2.putText(img, "no ball", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        return img
    c = (float(det.center[0] - 0.5), float(det.center[1] - 0.5))  # model pixels -> OpenCV's
    cv2.ellipse(img, (c, (float(det.axes[0]), float(det.axes[1])), det.angle), (0, 255, 0), 1)
    cv2.drawMarker(img, (int(round(det.px[0] - 0.5)), int(round(det.px[1] - 0.5))), (0, 255, 0), cv2.MARKER_CROSS, 12, 1)
    cv2.putText(img, f"d={det.d_px:.1f}px conf={det.conf:.2f} {det.mode} {det.polarity}", (8, 24),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    return img


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    cli.add_arguments(ap)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--frames", type=int, default=30)
    a = ap.parse_args()
    cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
    sensor = cli.sensor(a.camera, cam, **cli.options(a))
    if not isinstance(sensor, VisionSensor):  # camd's detections come over its socket: no frames to save
        raise SystemExit("snap reads usb: or video: frames (camd's are on its socket: vision/remote.py)")
    sensor.keep = 1
    got, t0 = [], time.monotonic()
    try:
        while len(got) < a.frames and time.monotonic() - t0 < 30 and not sensor.ended.is_set():
            got += sensor.update()
            time.sleep(0.005)
        if not got:
            print("no frames:", sensor.error or "the source gave none", file=sys.stderr)
            return 1
        gray = sensor.last_image
        det = sensor.log[-1][1] if sensor.log and sensor.log[-1][0] is not None else None
    finally:
        sensor.stop()
    assert gray is not None
    a.out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(a.out), annotate(gray, det))
    print(json.dumps(sensor.report(), indent=1, default=str))
    print(f"seen in {sum(f.px is not None for f in got)}/{len(got)} frames; picture: {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
