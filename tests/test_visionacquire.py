"""Acquisition searches within its deadline without weakening still or read gates."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.camera import visionacquire as acq
from hwc.motor.readhist import ReadHistory


class Feed:
    def __init__(self, moving=False, trusted=True):
        self.history = ReadHistory(6)
        self.stopped = False
        if trusted:
            for t in np.arange(0, 4.1, 0.01):
                q = np.full(6, t * 0.02 if moving else 0.0)
                self.history.feed(SimpleNamespace(t=[t] * 6, q=q))

    def start(self):
        pass

    def stop(self):
        self.stopped = True

    def feed_once(self):
        pass

    def at(self, times):
        return self.history.at(times)

    def why(self, t):
        return self.history.why(t)


def run(monkeypatch, counts, moving=False, trusted=True, frames=8, gap_at=None):
    clock = [0.0]
    feed = Feed(moving, trusted)
    progress = []
    monkeypatch.setattr(acq.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(acq, "machine_feed", lambda _: feed)
    monkeypatch.setattr(acq.camdfeed, "head", lambda: 0)

    def detections(since, wait):
        clock[0] += 0.07
        i = since + 1
        if i > len(counts):
            return {"dets": [], "gap": 0}
        ids = list(range(counts[i - 1]))
        return {
            "dets": [{"seq": i, "mono": clock[0], "ids": ids, "px": [[float(j), 0.0] for j in ids]}],
            "gap": int(i == gap_at),
        }

    monkeypatch.setattr(acq.camdfeed, "detections", detections)
    result = acq.acquire(SimpleNamespace(session=object()), frames=frames, on_frame=progress.append)
    assert feed.stopped
    return result, clock[0], progress


def test_searches_after_first_eight_incomplete_frames(monkeypatch):
    result, elapsed, progress = run(monkeypatch, [8] * 8 + [16] * 8)
    assert len(result["ids"]) == 16 and result["frames"] >= 3
    assert elapsed > 8 * 0.07 and elapsed < acq.ACQUIRE_S
    assert progress == list(range(1, 9))


def test_clean_first_window_returns_without_waiting(monkeypatch):
    result, elapsed, _ = run(monkeypatch, [16] * 30)
    assert len(result["ids"]) == 16 and elapsed == pytest.approx(8 * 0.07)


@pytest.mark.parametrize(
    "trusted,counts", [(True, [8] * 60), (False, [16] * 60)], ids=["few-corners", "no-encoder-reads"]
)
def test_no_qualified_window_is_refused(monkeypatch, trusted, counts):
    """The camera's corner count gates a still; with no trusted encoder read there is no offset to write, so no still either."""
    result, elapsed, _ = run(monkeypatch, counts, trusted=trusted)
    assert "q" not in result and elapsed >= acq.ACQUIRE_S


def test_encoder_motion_alone_is_not_a_gate(monkeypatch):
    """The camera's own rest decides the still: an encoder that moves while the plate is still is no refusal (the window's encoder mean is the
    offset's read, and a slip is the slip guard's alarm)."""
    result, elapsed, _ = run(monkeypatch, [16] * 30, moving=True)
    assert len(result["ids"]) == 16 and "q" in result and elapsed == pytest.approx(8 * 0.07)


def test_explicit_frame_count_keeps_window_contract(monkeypatch):
    result, elapsed, progress = run(monkeypatch, [8] * 6 + [16] * 10, frames=10)
    assert len(result["ids"]) == 16 and elapsed >= 10 * 0.07
    assert progress == list(range(1, 11))


def test_missing_detections_cannot_join_a_still(monkeypatch):
    result, _, _ = run(monkeypatch, [16] * 8, gap_at=5)
    assert "q" not in result
