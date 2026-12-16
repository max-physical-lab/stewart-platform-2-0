"""The Recorder's camera frames as columns (host/tapes/columns.py): what a run returns is what was fed, in order; the wire round trip is exact;
and a frame costs the Recorder a bounded number of bytes (the list of tuples it replaced cost ~400 B a frame: measured, #504)."""

from __future__ import annotations

import tracemalloc
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.tapes.columns import Floats, Frames
from host.tapes.runlog import Recorder

FRAME_BYTES_BUDGET = (
    250  # bytes a camera frame costs the Recorder: measured 172 as columns, 403 as the tuples they replaced
)


def _recorder() -> Recorder:
    """A Recorder attached to a stand-in host with no firmware (its run takes no HEALTH frames)."""
    host = SimpleNamespace(
        tick=lambda t, st: np.zeros(6), frame=lambda f: None, setpoint=np.zeros(6), sync=SimpleNamespace(theta=0.0)
    )
    return Recorder().attach(host, cast(Any, SimpleNamespace(has_firmware=False, health=lambda: [])))


def _frames(n: int, seed: int = 1):
    """n camera frames of a mix: no pixels, one ball row, twelve marker rows (some unseen), with and without a plate pose."""
    rng = np.random.default_rng(seed)
    for k in range(n):
        ready, t_exp = k * 0.00833 + 0.001, k * 0.00833
        if k % 5 == 0:
            px = None
        elif k % 5 == 1:
            px = np.array([[100.0 + k % 7, 200.0]])
        else:
            px = np.full((12, 2), np.nan)
            px[: k % 12, :] = rng.uniform(0, 640, (k % 12, 2))
        pose = None if k % 3 else rng.normal(0, 1, 6)
        yield ready, px, t_exp, pose


def _same(a: Any, b: Any) -> bool:
    """Both absent, or equal arrays (NaN where both are NaN)."""
    if a is None or b is None:
        return a is None and b is None
    return bool(np.array_equal(a, b, equal_nan=True))


def test_a_camera_frame_costs_the_recorder_under_the_budget():
    rec, n = _recorder(), 3000
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        for args in _frames(n):
            rec.frame_seen(*args)
        per = (tracemalloc.get_traced_memory()[0] - before) / n
    finally:
        tracemalloc.stop()
    assert per < FRAME_BYTES_BUDGET, per


def test_a_run_returns_the_frames_it_was_fed_in_order_and_the_wire_round_trip_keeps_them():
    rec = _recorder()
    fed = list(_frames(40))
    for args in fed:
        rec.frame_seen(*args)
    run = rec.run()
    assert len(run.frame_px) == len(run.frame_pose) == len(run.frame_t) == 40
    assert np.array_equal(run.frame_t, [a[0] for a in fed]) and np.array_equal(run.frame_truth_t, [a[2] for a in fed])
    assert all(_same(got, a[1]) for got, a in zip(run.frame_px, fed, strict=True))
    assert all(_same(got, a[3]) for got, a in zip(run.frame_pose, fed, strict=True))
    back = run.wire().unwire()
    assert all(_same(a, b) for a, b in zip(run.frame_px, back.frame_px, strict=True))
    assert all(_same(a, b) for a, b in zip(run.frame_pose, back.frame_pose, strict=True))


def test_frames_keep_their_rows_and_none_apart():
    f = Frames()
    f.add(0.5, None, 0.4, None)
    f.add(0.6, np.array([[1.0, 2.0]]), 0.5, np.arange(6.0))
    f.add(0.7, np.full((3, 2), np.nan), 0.6, None)
    px, pose = f.view()
    assert px[0] is None and px[1].shape == (1, 2) and px[2].shape == (3, 2) and np.isnan(px[2]).all()
    assert pose[0] is None and pose[1].shape == (6,) and np.array_equal(pose[1], np.arange(6.0)) and pose[2] is None
    assert f.has_pose() and f.exp.arr().tolist() == [0.4, 0.5, 0.6] and f.ready.arr().tolist() == [0.5, 0.6, 0.7]
    assert Floats().arr(6).shape == (0, 6) and Floats().arr().shape == (0,)
