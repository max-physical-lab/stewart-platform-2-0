"""vision/camd_video.py: every frame of a fake 50 fps camera into video.avi with one row each, and the ball head is not refused."""

import json
import time

import cv2

from tests.test_camd import LiveSrc, out  # noqa: F401 (the fixture)
from tests.waiting import holds_within
from vision import camd
from vision.target import Target


def test_video_keeps_every_frame_with_its_time(out):  # noqa: F811 the imported fixture, taken by name
    d = camd.Camd(lambda p: LiveSrc(), Target())
    assert d.record("v1", "video", 60)["ok"] and d.rec is None  # (rec None: a ball subscription is not refused)
    video = d.video
    assert video and holds_within(lambda: video.frames >= 10, 3.0)
    assert d.health()["video"]["name"] == "v1" and "frames" in d.stop()["msg"]
    rows = [json.loads(x) for x in (out / "v1" / "rows.jsonl").read_text().splitlines()]
    cap = cv2.VideoCapture(str(out / "v1" / "video.avi"))
    ok, img = cap.read()
    assert ok and img.shape[:2] == (480, 640) and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == len(rows) >= 10
    assert [r["k"] for r in rows] == list(range(len(rows))) and rows[0]["mono"] < rows[-1]["mono"] <= time.monotonic()
    assert d.health()["subscribers"] == 0 and d.health()["video"] is None
