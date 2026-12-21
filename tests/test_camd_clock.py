"""vision/camd.py on a fake clock: detection rates and a recording's expiry and stamps follow the set `now` (#549)."""

import json
import time

import numpy as np

from tests.camd_fakes import FakeSrc, out  # noqa: F401 (the `out` fixture)
from vision import camd_core as camd
from vision.source import Grab
from vision.target import Target
from vision.tap import TapSource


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


def _detections_on_a_fake_clock(
    monkeypatch, cam_fps: int, max_fps: float, asks: bool = True, secs: float = 1.5, ask_from: float = 0.0
) -> int:
    """Detections the head makes for a camera at `cam_fps` in `secs` s of the fake clock. The head's own loop (`_work`) runs on this thread,
    one frame per 1/cam_fps s; a consumer that never pauses asks before every frame (the real /detections call, wait 0) when `asks`, from
    `ask_from` s on (before that the head idles at 1 a second). Frame times are k / cam_fps: exact in binary, so the spacing 1/max_fps of
    the rate is exact too."""
    clock = _FakeClock()
    monkeypatch.setattr(camd, "time", clock)
    d = camd.Camd(
        lambda p: FakeSrc(), Target(), max_fps=max_fps
    )  # its own threads wait for a camera that sends no frame
    img = np.zeros((960, 1280), np.uint8)

    class Camera(TapSource):  # the tap _work reads: each read is the next camera frame, on the fake clock
        def __init__(self) -> None:
            super().__init__(d.src.info)
            self.k = 0

        def read(self, want=None):  # (the tap's `want` is not asked here: the head decodes what it detects)
            if self.k >= round(secs * cam_fps):
                return None
            clock.now = self.k / cam_fps
            self.k += 1
            if asks and clock.now >= ask_from:
                d.detections(d.seq, 0.0)
            return Grab(img, clock.now, None, self.k)

    d.work(Camera())
    d.src.close()
    return d.seq


def test_a_recording_on_the_fake_clock_expires_and_stamps_on_it(monkeypatch, out):  # noqa: F811 (out: the fixture)
    """Patching camd.time before constructing Camd (the pattern above) drives the recording too: the 60 s taken at fake
    1000.0 expires at fake 1061.0, and the row's wall is the fake clock's, not the real one's."""
    clock = _FakeClock()
    clock.now = 1000.0
    monkeypatch.setattr(camd, "time", clock)
    d = camd.Camd(lambda p: FakeSrc(), Target())
    try:
        d.record("fakeclock", "plate", 60)
        img = np.zeros((960, 1280), np.uint8)
        ids, px = np.array([3, 4]), np.array([[1.0, 2.0], [3.0, 4.0]])
        d.log_frame(img, 1000.0, ids, px)
        clock.now = 1061.0  # past the 60 s the recording was taken for, on the fake clock
        d.log_frame(img, 1061.0, ids, px)  # expired: ends the recording, writes no row
        assert d.rec is None
        rows = [json.loads(line) for line in (out / "fakeclock" / "rows.jsonl").read_text().splitlines()]
        assert rows[0]["wall"] == 1000.0 and rows[0]["mono"] == 1000.0 and len(rows) == 1
    finally:
        d.stop()
        d.src.close()


def test_a_consumer_that_asks_without_pause_gets_max_fps(monkeypatch):
    """A camera at 64 frames a second and a consumer that asks before every frame: detection runs at max_fps, 8 a second (12 in 1.5 s, one
    per 1/8 s), not at the 1 s idle rate and not at every frame. On a fake clock, so the count holds on a loaded computer."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=64, max_fps=8.0) == 12


def test_a_consumer_is_never_throttled_below_what_the_camera_gives(monkeypatch):
    """A camera slower than max_fps (4 a second, max 8): a consumer that never pauses gets every frame (6 in 1.5 s)."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=4, max_fps=8.0) == 6


def test_without_asks_the_head_runs_at_the_idle_rate(monkeypatch):
    """The asks are what raise the rate: a consumer that never asks gets one detection per IDLE_S
    (frames at 0 s only in 1.5 s; #550: the idle search at 1/s was the idle CPU even at half size)."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=64, max_fps=8.0, asks=False) == 1


def test_a_consumer_that_starts_asking_mid_idle_gets_max_fps_from_its_first_ask(monkeypatch):
    """The ask ends the head's 1 s idle wait (the wake): asking from 0.5 s, in the middle of that wait, detects at once and then at max_fps:
    1 idle detection at 0 s and 8 from 0.5 s (9 in 1.5 s). Without the wake the first asked detection waits for the idle wait to end at
    1.0 s, which is 5 in all."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=64, max_fps=8.0, ask_from=0.5) == 9
