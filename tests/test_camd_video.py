"""vision/camd_video.py: every frame of a fake 50 fps camera into video.avi with one row each, and the ball head is not refused."""

import json
import time
from unittest.mock import Mock

import cv2
import pytest

from tests.test_camd import LiveSrc, out  # noqa: F401 (the fixture)
from tests.waiting import holds_within
from vision import camd_core as camd
from vision.target import Target


@pytest.fixture
def video_camera(out, request):  # noqa: F811 the shared output fixture is injected by pytest
    source = LiveSrc()
    request.addfinalizer(source.close)
    camera = camd.Camd(lambda profile: source, Target())
    request.addfinalizer(camera.stop)
    return camera, out


def test_video_keeps_every_frame_with_its_time(video_camera):
    d, output_dir = video_camera
    assert d.record("v1", "video", 60)["ok"] and d.rec is None  # (rec None: a ball subscription is not refused)
    video = d.video
    assert video and holds_within(lambda: video.frames >= 10, 3.0)
    assert d.health()["video"]["name"] == "v1" and "frames" in d.stop()["msg"]
    rows = [json.loads(x) for x in (output_dir / "v1" / "rows.jsonl").read_text().splitlines()]
    cap = cv2.VideoCapture(str(output_dir / "v1" / "video.avi"))
    try:
        ok, img = cap.read()
        assert ok and img.shape[:2] == (480, 640) and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == len(rows) >= 10
    finally:
        cap.release()
    assert [r["k"] for r in rows] == list(range(len(rows))) and rows[0]["mono"] < rows[-1]["mono"] <= time.monotonic()
    assert d.health()["subscribers"] == 0 and d.health()["video"] is None


def test_a_video_writer_that_did_not_open_records_no_frames(video_camera, monkeypatch, caplog):
    d, output_dir = video_camera
    unopened = cv2.VideoWriter()
    monkeypatch.setattr(cv2, "VideoWriter", Mock(return_value=unopened, fourcc=cv2.VideoWriter.fourcc))
    assert d.record("bad", "video", 60)["ok"]
    video = d.video
    assert video is not None
    assert holds_within(lambda: not video.running() or video.frames > 0, 3.0)
    assert video.frames == 0 and not video.running()
    assert (output_dir / "bad" / "rows.jsonl").read_text() == ""
    assert not (output_dir / "bad" / "video.avi").exists()
    assert d.health()["subscribers"] == 0
    assert "could not open AVI writer" in caplog.text
