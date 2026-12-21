"""vision/camd.py (#491, cut d): the saved PNGs are written by the writer thread, not the detector's. On a recorded sequence of rendered board
views, every image is on disk byte-equal to what cv2 encodes for the frame the detector saw (the old inline cv2.imwrite's bytes), decodes back
to that frame, and detecting again from the file gives the logged detections bit for bit. A full queue drops the image, counted; the row
says img null."""

from __future__ import annotations

import io
import json
import threading
import time

import cv2
import numpy as np

from tests.test_camd import FakeSrc
from tests.boardsynth import render
from tests.waiting import holds_within
from vision import camd_core as camd
from vision.target import Target, detect

K = np.array([[650.0, 0, 642.0], [0, 652.0, 476.0], [0, 0, 1]])
DIST = np.array([-0.30, 0.10, 0.001, -0.0005, -0.015])  # a wide lens's barrel


def _view(t: Target, rx: float, ry: float, rz: float, z: float):
    R = cv2.Rodrigues(np.radians([rx, ry, rz]))[0]
    return R, -R @ np.r_[t.size() / 2, 0] + np.array([0.0, 0.0, z])


def _recording(d: camd.Camd, tmp, seconds: float = 600.0):
    out = tmp / "rec"
    out.mkdir()
    fh = io.StringIO()
    d.rec = {
        "name": "t",
        "mode": "plate",
        "until": time.monotonic() + seconds,
        "dir": out,
        "fh": fh,
        "count": 0,
        "last_img": -1e9,
    }
    return out, fh


def test_each_saved_image_is_the_frame_the_detector_saw_bit_for_bit(tmp_path):
    t = Target()
    d = camd.Camd(lambda p: FakeSrc(), t)
    try:
        out, fh = _recording(d, tmp_path)
        frames = [
            render(t, K, DIST, *_view(t, *v), seed=i)
            for i, v in enumerate([(0, 0, 0, 140), (6, -4, 20, 125), (-10, 8, -15, 160)])
        ]
        for i, img in enumerate(frames):
            ids, px = detect(t, img, d.det)
            d.log_frame(img, 100.0 + i, ids, px)  # plate mode: one image a second apart
        assert holds_within(lambda: len(list(out.glob("*.png"))) == len(frames), 10.0)
        rows = [json.loads(ln) for ln in fh.getvalue().splitlines()]
        assert d.png_dropped == 0 and d.png_failed == 0
        for row, img in zip(rows, frames, strict=True):
            written = (out / row["img"]).read_bytes()
            ok, enc = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
            assert ok and written == enc.tobytes()  # the same bytes the inline imwrite wrote
            back = cv2.imread(str(out / row["img"]), cv2.IMREAD_UNCHANGED)
            assert back is not None
            assert np.array_equal(back, img)
            ids, px = detect(t, back, d.det)  # detecting the recorded frame again reproduces the logged detection
            assert ids.tolist() == row["ids"] and np.round(px, 3).tolist() == row["px"]
            assert len(row["ids"]) > 0  # (the views are real: corners were found, the comparison is not of nothing)
    finally:
        d.src.close()


def test_a_full_queue_drops_the_image_counted_and_the_row_says_no_image(tmp_path, monkeypatch):
    release = threading.Event()
    real = cv2.imwrite

    def slow(path, img, params):  # a writer held up, as a slow disk would hold it
        release.wait(20)
        return real(path, img, params)

    monkeypatch.setattr(cv2, "imwrite", slow)
    t = Target()
    d = camd.Camd(lambda p: FakeSrc(), t)
    try:
        out, fh = _recording(d, tmp_path)
        frame = np.zeros((960, 1280), np.uint8)
        d.log_frame(frame, 100.0, np.zeros(0, int), np.zeros((0, 2)))
        assert holds_within(
            lambda: d.png_q.empty(), 5.0
        )  # the writer took it: it is in the held write, the queue is empty
        for i in range(1, camd.PNG_QUEUE + 4):  # PNG_QUEUE queued, 3 more than that
            d.log_frame(frame, 100.0 + i, np.zeros(0, int), np.zeros((0, 2)))
        rows = [json.loads(ln) for ln in fh.getvalue().splitlines()]
        assert len(rows) == camd.PNG_QUEUE + 4
        assert d.png_dropped == 3 and sum(r["img"] is None for r in rows) == 3
        release.set()
        assert holds_within(lambda: len(list(out.glob("*.png"))) == camd.PNG_QUEUE + 1, 20.0)
        assert d.health()["png_dropped"] == 3
    finally:
        release.set()
        d.src.close()
