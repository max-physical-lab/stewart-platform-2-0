"""One consumer's view of camd's frames: a TapSource per consumer, so a slow consumer never holds up another.

The grab thread calls `put(grab)` for every frame; `read()` blocks until a frame newer than the last one read arrives (the
older ones are dropped: a consumer always gets the newest, and `skipped` counts them) or the tap is closed. Closing the camera closes every tap.
"""

from __future__ import annotations

import threading
import time

from .source import Grab, Source, Want, always


class TapSource(Source):
    virtual = False  # frames come off the wall clock, like the camera they tap

    def __init__(self, info: dict):
        self.info = info
        self._newest: Grab | None = None
        self._cv = threading.Condition()
        self._put = 0  # frames put
        self._read = 0  # frames read
        self.skipped = 0  # frames put that the consumer, once reading, never got: it was busy (#1008)
        self._closed = False

    def put(self, g: Grab) -> None:
        with self._cv:
            if not self._closed:
                self._newest, self._put = g, self._put + 1
                self._cv.notify_all()

    def read(self, want: Want = always) -> Grab | None:  # (camd decodes before a put: `want` is not asked here)
        with self._cv:
            while self._put == self._read and not self._closed:
                self._cv.wait()
            if self._put == self._read:
                return None  # closed, and nothing newer than the last read
            if self._read:
                self.skipped += self._put - self._read - 1
            self._read = self._put
            return self._newest

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self._cv.notify_all()

    def now(self) -> float:
        return time.monotonic()
