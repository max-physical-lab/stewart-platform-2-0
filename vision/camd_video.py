"""Every frame camd grabs, as a video, so a balance run can be read frame by frame: <board_dir>/<name>/video.avi (MJPG, gray, half size)
and rows.jsonl (row k is video frame k: mono, wall, index). `mono` is the host's tick clock, so a frame matches the run's tape. Its own
tap and not camd.rec: a board recording holds the board profile and refuses the ball head, this one runs beside it. A slow disk drops
frames (a gap in `index`); it never holds up the ball head."""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
from hwc.ops.jsonlog import event

if TYPE_CHECKING:
    from .camd_core import Camd

_LOG = logging.getLogger("vision.camd_video")

PLAY_FPS = 90  # the container's nominal rate only: a frame's time is its row


class Video:
    def __init__(self, camd: Camd, d: Path, seconds: float):
        self.camd, self.dir, self.frames = camd, d, 0
        self.until = time.monotonic() + seconds
        self.done = (
            False  # the run's end: set before it asks camd to settle the profile (the thread is still alive then)
        )
        self.tap = camd.tap()
        self.thread = threading.Thread(target=self._run, daemon=True, name="video")
        self.thread.start()

    def running(self) -> bool:
        return self.thread.is_alive() and not self.done

    def stop(self) -> str:
        self.camd.untap(self.tap)  # closes it: the reader leaves its wait and closes the files
        self.thread.join(timeout=5.0)
        return f"{self.dir}: {self.frames} frames"

    def _run(self) -> None:
        out = None
        try:
            with open(self.dir / "rows.jsonl", "w") as fh:
                while (g := self.tap.read()) is not None and time.monotonic() < self.until:
                    if g.image is None:  # (not decoded: it came before this tap)
                        continue
                    size = (g.image.shape[1] // 2, g.image.shape[0] // 2)
                    if out is None:
                        path = self.dir / "video.avi"
                        out = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"MJPG"), PLAY_FPS, size, False)
                        if not out.isOpened():
                            event(
                                _LOG,
                                logging.ERROR,
                                "video_open_failed",
                                f"could not open AVI writer for {path}; check the destination and MJPG support",
                            )
                            return
                    out.write(cv2.resize(g.image, size, interpolation=cv2.INTER_AREA))
                    wall = time.time() - (time.monotonic() - g.t_recv)
                    fh.write(
                        json.dumps(
                            {"k": self.frames, "mono": round(g.t_recv, 6), "wall": round(wall, 4), "index": g.index}
                        )
                        + "\n"
                    )
                    self.frames += 1
        finally:
            if out is not None:
                out.release()
            self.camd.untap(self.tap)  # (the time ran out: no more decoding for it)
            self.done = True
            self.camd.settle()  # (a board profile asked while it ran: #1180)
