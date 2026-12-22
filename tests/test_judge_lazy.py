"""The vision judge is a lazy worker (host/camera/visionwork.py judge_worker) and the slip guard (#374) still sees a slipped crank through it:
the stream runs from the start without a child, the first detection starts one, a quiet spell ends it, and the next detection starts another whose
rows trip the guard as the first one's did. The child here is a stand-in judge that reports leg 0 twenty degrees off its read; the stream, the
worker and the guard are the real ones."""

from __future__ import annotations
from types import SimpleNamespace

import threading
from typing import Any, cast

import numpy as np

from host.base.worker import Worker, idle_after
from host.calrun.slipguard import SlipGuard
from host.camera import visionwork
from host.camera.visionstream import VisionStream
from tests.waiting import holds_within
from tests.livestub import live_stub

IDLE = 0.5  # s: the test's idle bound (the child's build is the stand-in's: ~1 s of imports)
N_IDS = 12  # corners per detection (host/cal/stills.py MIN_IDS: fewer are not judged)


class SlippedJudge:
    """The child's state: what VisionWork.judge answers for a still whose leg 0 is 20° off its read."""

    def judge(self, call, still, geom=None):
        q = np.asarray(still["q"], float)
        return {
            "e_deg": [20.0, 0, 0, 0, 0, 0],
            "rms_px": 0.3,
            "corners": len(still["ids"]),
            "bad": [0],
            "q_rad": q.tolist(),
            "mono": still["mono"],
            "plate": None,
        }


class _Reads:
    def start(self):
        pass

    def stop(self):
        pass

    def at(self, t):
        return np.zeros((len(t), 6)), np.zeros((len(t), 6))  # (at rest: no speed, so no row uncertainty)

    def at_with_source(self, t):
        q, v = self.at(t)
        return q, v, None  # (no source to bind: ReadHistory's base reports None, which stays current)

    def source_current(self, source):
        return source is None

    def why(self, t):
        return ""


class _Camd:
    """camd's detections, handed out as the test queues them."""

    def __init__(self):
        self.lock, self.queue, self.seq = threading.Lock(), [], 0

    def send(self, n: int) -> None:
        with self.lock:
            for _ in range(n):
                self.seq += 1
                self.queue.append(
                    {
                        "seq": self.seq,
                        "mono": float(self.seq),
                        "wall": float(self.seq),
                        "ids": list(range(N_IDS)),
                        "px": [[1.0, 2.0]] * N_IDS,
                    }
                )

    def fetch(self, since, wait):
        if since is None:
            return {"head": self.seq}
        with self.lock:
            out, self.queue = self.queue, []
        if not out:
            threading.Event().wait(min(wait, 0.01))
        return {"gap": 0, "dets": out}


def _burst(burst, w, camd, rows, held, guard, stream, live) -> None:
    """One burst of detections: judged by a child started for it, the guard trips, and the quiet spell after ends that child."""
    first = w.proc
    camd.send(guard.k + 2)
    assert holds_within(lambda: len(rows) >= burst * (guard.k + 2), 60), (
        f"burst {burst}: the detections were not judged ({stream.counts})"
    )
    assert holds_within(lambda: len(held) == burst, 10)
    assert guard.tripped and guard.tripped["legs"] == [0], f"burst {burst}: the slip guard did not trip"
    old = w.proc
    assert old is not first and old is not None
    assert (
        holds_within(lambda: not old.is_alive(), 60) and w.retired
    )  # (the quiet spell ends the child: the next burst starts another)
    live.session.machine.zeros_unverified = None  # (the zero check that clears a trip: host/calrun/zerocheck.py)


def test_the_slip_guard_trips_through_a_judge_that_starts_with_the_detections_and_ends_when_they_stop(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(visionwork, "IDLE_S", IDLE)
    w = Worker("test_judge_lazy:SlippedJudge", idle=IDLE)
    camd, rows, held = _Camd(), [], []
    live = live_stub(
        session=SimpleNamespace(
            machine=SimpleNamespace(zeros_unverified=None, zeros_injected=None),
            host=SimpleNamespace(mode=None),
            calib_path=str(
                tmp_path / "calibration.json"
            ),  # (the guard's pending check reads the store; no file: nothing pending)
            geom=None,
        ),
        hold=held.append,
    )
    guard = SlipGuard(cast(Any, live))

    def on_row(row):
        rows.append(row)
        guard.consume(row)

    stream = VisionStream(reads=cast(Any, _Reads()), store_path="x", on_row=on_row, worker=w, fetch=camd.fetch)
    stream.start()
    try:
        assert w.proc is None and rows == [], "the judge child started with the stream, before any detection"
        for burst in (1, 2):
            _burst(burst, w, camd, rows, held, guard, stream, live)
    finally:
        stream.stop()
        w.close()


def test_the_judge_worker_is_lazy_and_its_bound_is_the_break_even_of_its_start():
    w = visionwork.judge_worker({})
    try:
        assert w.proc is None and w.idle == visionwork.IDLE_S == idle_after(visionwork.START_S)
    finally:
        w.close()
