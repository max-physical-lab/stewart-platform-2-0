"""Shared test doubles for the camd tests: scripted cameras, the frame factory, the output fixture, and the fake clock."""

import threading
import time

import numpy as np
import pytest

from vision import camd
from vision.source import Grab, Source


class FakeSrc(Source):
    """A scripted camera: each read() pops the next item (a Grab, None, or an exception to raise); when the script runs out it
    blocks like a live camera with no frames, until close()."""

    info = {"size": [1280, 960], "fourcc": "MJPG", "fps": 30.0}

    def __init__(self, script=(), pace: float = 0.0):
        self.script, self.pace, self.stop = list(script), pace, threading.Event()

    def read(self, want=None):  # (every frame is decoded: `want` is not asked)
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            time.sleep(self.pace)
            return item
        self.stop.wait()
        return None

    def close(self):
        self.stop.set()



class LiveSrc(FakeSrc):
    """A camera at 50 fps: each frame's arrival is stamped when it is read (FakeSrc's frames carry their construction time)."""

    def read(self, want=None):
        if self.stop.wait(0.02):
            return None
        return Grab(np.zeros((960, 1280), np.uint8), time.monotonic(), None, 0)



def frame(i: int = 0) -> Grab:
    return Grab(np.zeros((960, 1280), np.uint8), time.monotonic(), None, i)



@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    return tmp_path / "board"



class _FakeClock:
    """camd's clock for one test (vision/camd.py reads time.monotonic and time.time): the test sets `now`, so a count of detections does
    not depend on how fast this computer runs the detector (#549)."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def strftime(self, fmt: str) -> str:
        return time.strftime(fmt, time.localtime(self.now))

