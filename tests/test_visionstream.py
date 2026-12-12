"""host/camera/visionstream.py: one row per detection, paired with the crank at its exposure (arrival − τ), judged, with its own uncertainty.
The camera (camd), the machine's status and the judge child are faked; no hardware."""

import math
import time
from concurrent.futures import Future
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from host.link.readhist import ReadFeed
from host.camera.visionstream import ROW_SIGMA_DEG, VisionStream
from host.base.worker import Worker

LEGS = 6


class FakeWorker:
    """The judge child: every call answers with a settled future (or a pending one the test resolves), and is recorded."""

    def __init__(self, e=(0.1, -0.2, 0.0, 0.3, 0.0, -0.1), rms_px=0.4, fail=None, hold=False):
        self.e, self.rms_px, self.fail, self.hold = list(e), rms_px, fail, hold
        self.calls, self.futures, self.geoms = [], [], []

    def call(self, name, store, still, geom=None):
        self.calls.append(still)
        self.geoms.append(geom)
        f = Future()
        self.futures.append(f)
        if not self.hold:
            self.settle(f)
        return f

    def settle(self, f):
        if self.fail:
            f.set_exception(RuntimeError(self.fail))
        else:
            f.set_result({"e_deg": self.e, "rms_px": self.rms_px, "corners": 40, "bad": [], "q_rad": [0.0] * LEGS, "mono": 0.0})

    def close(self):
        pass


def linear_reads(stream, v=1.0, t0=0.0, t1=3.0, hz=67.0):
    """The encoders: every drive read at its own stamp along q = v·t (rad, all legs alike), zero offset 0."""
    for k in range(int(t0 * hz), int(t1 * hz)):
        t = k / hz
        stamps = np.full(LEGS, t) + np.arange(LEGS) * 1e-4
        stream.hist.feed(SimpleNamespace(t=stamps, q=v * stamps))


def det(seq, mono, ids=None):  # (ruff B008: no call in a default; the 40 ids are the default)
    ids = tuple(range(40)) if ids is None else ids
    return {"seq": seq, "mono": mono, "wall": 1_700_000_000.0 + mono, "ids": list(ids), "px": [[0.0, 0.0]] * len(list(ids))}


def make(rows, worker=None, tau=0.03, tau_sd=2e-4, exposure=1 / 30, geom=lambda: None):
    """A stream whose reads are fed by the test (its ReadFeed is never started: no machine here)."""
    reads = ReadFeed(lambda: None, lambda: np.zeros(LEGS))
    return VisionStream(
        reads=reads,
        store_path="calibration.json",
        on_row=rows.append,
        tau_s=tau,
        tau_sd_s=tau_sd,
        exposure_s=exposure,
        fetch=lambda s, w: {"head": 0, "dets": []},
        worker=cast(Worker, worker or FakeWorker()),
        geom=geom,
    )  # (a stand-in with the judge's call())


def drain(s):
    s.collect()


def test_a_row_pairs_the_crank_at_its_exposure_not_at_its_arrival():
    rows, w = [], FakeWorker()
    s = make(rows, w, tau=0.03)
    linear_reads(s, v=1.0)
    s.submit(det(1, mono=2.0))
    drain(s)
    assert len(rows) == 1 and rows[0]["ok"] and rows[0]["trusted"] is not None
    assert abs(rows[0]["t_exp"] - 1.97) < 1e-12
    # the still the judge got: the crank angle at the exposure, 1.97 rad (q = v·t)
    assert abs(w.calls[0]["q"][0] - 1.97) < 1e-6
    assert abs(rows[0]["read_deg"][0] - math.degrees(1.97)) < 1e-3
    assert rows[0]["e_deg"] == [0.1, -0.2, 0.0, 0.3, 0.0, -0.1]


def test_no_trusted_reads_around_the_exposure_is_a_row_that_is_not_judged():
    rows, w = [], FakeWorker()
    s = make(rows, w, tau=0.03)
    linear_reads(s, v=1.0, t0=1.0, t1=2.0)
    s.submit(det(1, mono=0.5))  # before the first read kept
    drain(s)
    assert len(rows) == 1 and rows[0]["ok"] is False and "no trusted encoder reads" in rows[0]["why"]
    assert w.calls == []  # the judge is not asked for a crank it does not have


def test_a_fast_crank_makes_an_untrusted_row_and_a_slow_one_a_trusted_row():
    rows = []
    s = make(rows, tau_sd=1e-3, tau=0.03)
    linear_reads(s, v=10.0)  # 573 °/s: the time's uncertainty alone is ~10°
    s.submit(det(1, mono=2.0))
    drain(s)
    assert rows[-1]["sigma_deg"] > ROW_SIGMA_DEG and rows[-1]["trusted"] is False
    rows.clear()
    s2 = make(rows, tau_sd=2e-4, tau=0.03)
    linear_reads(s2, v=0.01)  # 0.57 °/s: sigma ~ 0.6·(0.2 ms, half exposure 17 ms) ≈ 0.01°
    s2.submit(det(1, mono=2.0))
    drain(s2)
    assert rows[-1]["trusted"] is True and rows[-1]["sigma_deg"] < ROW_SIGMA_DEG


def test_an_unknown_offset_bounds_the_time_by_the_estimators_range_so_a_still_row_is_trusted_and_a_moving_one_not():
    """τ unmeasured: the offset used (0) is off by at most visiondelay's range, HI. A row at rest does not depend on it (σ 0: trusted; every
    row was untrusted, at rest too, until 11-30); at 0.01 rad/s (0.57°/s) the bound is 0.086° (trusted), at 1 rad/s 8.6° (not)."""
    from host.camera.visiondelay import HI

    for v, trusted in ((0.0, True), (0.01, True), (1.0, False)):
        rows = []
        s = make(rows, tau_sd=math.nan)
        linear_reads(s, v=v)
        s.submit(det(1, mono=2.0))
        drain(s)
        r = rows[-1]
        want = math.degrees(v * math.sqrt(HI**2 + (1 / 60) ** 2))
        assert r["ok"] and r["tau_known"] is False and r["tau_sd_s"] is None and r["trusted"] is trusted, (v, r)
        assert r["sigma_deg"] == pytest.approx(want, abs=1e-4)


def test_a_failed_judge_is_a_row_that_says_why():
    rows = []
    s = make(rows, FakeWorker(fail="FK did not converge"))
    linear_reads(s, v=1.0)
    s.submit(det(1, mono=2.0))
    drain(s)
    assert rows[-1]["ok"] is False and "FK did not converge" in rows[-1]["why"]


def test_rows_come_out_in_detection_order_behind_a_slow_judge():
    rows = []
    w = FakeWorker(hold=True)
    s = make(rows, w)
    linear_reads(s, v=0.01)
    s.submit(det(1, mono=2.0))
    s.submit(det(2, mono=2.05))
    s.collect()
    assert rows == []  # the first judge is still running: nothing passes it
    for f in w.futures:
        w.settle(f)
    s.collect()
    assert [r["seq"] for r in rows] == [1, 2]


def sin_truth(t):
    """The true crank angles (rad) at host time t (any shape) -> (..., legs): a 1 Hz sinusoid of 0.2 rad, each leg its own phase."""
    phase = np.linspace(0.0, 1.3, LEGS)
    return 0.2 * np.sin(2 * np.pi * np.asarray(t, float)[..., None] + phase)


class SinJudge(FakeWorker):
    """The judge for the true crank at the still's exposure (arrival − tau_true): e = true − q, exactly as host/camera/visionwork.py reports it."""

    def __init__(self, tau_true):
        super().__init__()
        self.tau_true = tau_true

    def call(self, name, store, still, geom=None):
        q = np.asarray(still["q"], float)
        e = np.degrees(sin_truth(still["mono"] - self.tau_true) - q)
        f = Future()
        f.set_result({"e_deg": e.tolist(), "rms_px": 0.3, "corners": 40, "bad": [], "q_rad": q.tolist(), "mono": still["mono"]})
        self.calls.append(still)
        return f


def test_the_stream_measures_its_own_offset_from_the_motion_it_saw():
    tau_true = 0.031
    rows = []
    s = make(rows, SinJudge(tau_true), tau=0.0, tau_sd=math.nan)
    for k in range(int(4.0 * 67)):  # the encoders: each drive read at its own stamp, the cranks on a 1 Hz sinusoid
        stamps = np.full(LEGS, k / 67) + np.arange(LEGS) * 1e-4
        s.hist.feed(SimpleNamespace(t=stamps, q=sin_truth(stamps)[np.arange(LEGS), np.arange(LEGS)]))
    for seq, arr in enumerate(np.arange(0.5, 3.5, 0.1), 1):  # the camera's frames, arriving at 10 Hz
        s.submit(det(seq, mono=float(arr)))
    s.collect()
    assert len(rows) == 30 and all(r["ok"] for r in rows)
    lag = s.estimate_tau()
    assert lag.ok and abs(lag.tau - tau_true) < 1e-3, lag
    s.set_tau(lag.tau, lag.sd)
    assert s.tau == lag.tau and s.estimate_tau().ok  # (the stream keeps its estimate's samples)


def test_a_frame_with_too_few_corners_is_a_row_that_says_so_not_a_judge_call():
    """A dark frame (felix at dusk: 1 corner) went to the judge and came back as OpenCV's solvePnP assertion."""
    rows, w = [], FakeWorker()
    s = make(rows, w)
    linear_reads(s, v=0.0)
    s.submit(det(1, mono=2.0, ids=range(3)))
    drain(s)
    assert not rows[-1]["ok"] and "3 corners seen" in rows[-1]["why"] and s.counts["few"] == 1


def test_each_row_is_judged_on_the_legs_the_session_drives_at_that_row():
    """host/camera/visionwork.py applied_geom: the identification the host drives goes with each still, read at the row (a new session's
    legs from its next row), so the judge's errors are in the host's frame, never a store's newer fit."""
    rows, w = [], FakeWorker()
    held: list[dict | None] = [None]
    s = make(rows, w, geom=lambda: held[0])
    linear_reads(s, v=1.0)
    s.submit(det(1, mono=2.0))
    held[0] = {"mech": {"legs": [0.0] * 66}}
    s.submit(det(2, mono=2.5))
    drain(s)
    assert w.geoms == [None, {"mech": {"legs": [0.0] * 66}}]


PLATE = [1.0, 2.0, 60.0, 0.1, 0.2, 0.3]  # (mm, deg): the still's plate pose the judge child reports


class PlateWorker(FakeWorker):
    """The judge child, with the plate pose of each still (its `plate`)."""

    def settle(self, f):
        f.set_result({"e_deg": self.e, "rms_px": self.rms_px, "corners": 40, "bad": [], "q_rad": [0.0] * LEGS, "mono": 0.0, "plate": PLATE})


def test_a_judged_still_hands_its_plate_pose_and_exposure_instant_to_on_pose():
    rows, got = [], []
    s = make(rows, PlateWorker(), tau=0.03)
    s.on_pose = lambda pose, t: got.append((np.asarray(pose, float), t))
    linear_reads(s, v=1.0)
    s.submit(det(1, mono=2.0))
    drain(s)
    assert len(got) == 1 and np.array_equal(got[0][0], PLATE) and abs(got[0][1] - 1.97) < 1e-12  # t = arrival − τ: the exposure


def test_a_still_with_no_read_still_hands_its_plate_pose_to_on_pose():
    """The whole-turn recovery needs the camera's pose exactly when a leg has no read (REAL 12-12: four legs refused as ambiguous, no pose ever
    reached the host, so no reference could be chosen): the row stays not judged, the pose (pixels only) still goes out."""
    rows, got, w = [], [], PlateWorker()
    s = make(rows, w, tau=0.03)
    s.on_pose = lambda pose, t: got.append(np.asarray(pose, float))
    linear_reads(s, v=1.0, t0=1.0, t1=2.0)
    s.submit(det(1, mono=0.5))  # before the first read kept
    drain(s)
    assert rows[0]["ok"] is False and "no trusted encoder reads" in rows[0]["why"]
    assert len(w.calls) == 1 and len(got) == 1 and np.array_equal(got[0], PLATE)


def test_a_judge_that_fails_on_a_still_with_no_read_says_both_in_the_row():
    """#672: the pose-only judge of a still with no read failing was reported as only "no trusted encoder reads": its error is said beside it."""
    rows, w = [], FakeWorker(fail="FK did not converge")
    s = make(rows, w, tau=0.03)
    s.on_pose = lambda pose, t: None
    linear_reads(s, v=1.0, t0=1.0, t1=2.0)
    s.submit(det(1, mono=0.5))
    drain(s)
    why = rows[0]["why"]
    assert rows[0]["ok"] is False and "no trusted encoder reads" in why and "the judge failed: RuntimeError: FK did not converge" in why


def test_a_still_whose_pixels_do_not_fit_gives_no_plate_pose():
    rows, got = [], []
    s = make(rows, PlateWorker(rms_px=1e3), tau=0.03)
    s.on_pose = lambda pose, t: got.append(t)
    linear_reads(s, v=1.0)
    s.submit(det(1, mono=2.0))
    drain(s)
    assert rows[0]["ok"] and got == []


def test_a_judge_without_a_plate_gives_no_plate_pose():
    rows, got = [], []
    s = make(rows, FakeWorker(), tau=0.03)  # (the board model's judge: no plate)
    s.on_pose = lambda pose, t: got.append(t)
    linear_reads(s, v=1.0)
    s.submit(det(1, mono=2.0))
    drain(s)
    assert rows[0]["ok"] and got == []


def test_a_restarted_camd_is_followed_from_its_new_head():
    """12-05: a REAL deploy restarted camd; its detections numbered from 0 again, the stream asked past the new head and every call was
    refused (25 min of rows lost, the slip guard blind). After a failed call the stream reads the head: behind it, it starts there."""
    import threading

    rows: list = []
    s = make(rows)
    calls, seen = [], threading.Event()

    class Camd:
        head, restarted = 500, False

    def fetch(since, wait):
        calls.append(since)
        if since is None:
            return {"head": Camd.head, "dets": []}
        if since > Camd.head:
            raise RuntimeError(f"camd /detections: 400 since {since} is past the head {Camd.head}")
        if Camd.restarted and since == 3:
            seen.set()
        return {"head": Camd.head, "gap": 0, "dets": []}

    s.fetch = fetch
    s.start()
    try:
        deadline = time.monotonic() + 5
        while 500 not in calls and time.monotonic() < deadline:
            time.sleep(0.01)
        Camd.head, Camd.restarted = 3, True  # (a new camd: its numbers start again, behind the stream's)
        assert seen.wait(5), calls[-5:]
        assert s.counts["restarts"] == 1
    finally:
        s.stop()
