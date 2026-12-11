"""host/calrun/slipwatch.py: the slip sentinel holds gravity against the reads at rest, K holds over the floor in a row are a slip, and it never reads while the plate or the ESP's stream is someone else's."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from kin.crank import CrankIK

from host.cal import imucal
from host.calrun import slipsolve, slipwatch
from tests.built import fresh_rig


@pytest.fixture
def rig():
    r = fresh_rig()
    return CrankIK(r), imucal.ideal(r)


def watcher(monkeypatch, tmp_path, rig, q, g, mode="idle", fault="", streaming=False):
    ik, cal = rig
    status = SimpleNamespace(q=q, state="stopped", fault=fault)
    machine = SimpleNamespace(status=lambda: status)
    live = SimpleNamespace(session=SimpleNamespace(mode=mode, machine=machine, calib=SimpleNamespace(zero_error=np.zeros(6)), host=SimpleNamespace(ik=ik)))
    monkeypatch.setattr(slipwatch, "store", lambda s: SimpleNamespace(read=lambda: {}))
    monkeypatch.setattr(slipwatch.imucal, "of", lambda doc: cal)
    monkeypatch.setattr(slipwatch.imuturn, "gravity", lambda m, c: g(status) if callable(g) else g)
    monkeypatch.setattr(slipwatch.realesp, "streaming", lambda m: streaming)
    w = slipwatch.SlipWatch(live, tmp_path)
    w.set(True)
    return w


def sensor_g(rig, q):
    ik, cal = rig
    return np.linalg.inv(cal.A) @ slipsolve._plate_vertical(ik, cal, q)  # what the sensor feels at the truth `q`


def test_the_streak_makes_a_slip_only_after_k_holds():
    streak, out = 0, []
    for tilt in (0.3, 2.0, 2.0, 0.4, 2.0, 2.0, 2.0):
        status, streak = slipwatch.judge(tilt, streak)
        out.append(status)
    assert out == ["ok", "suspect", "suspect", "ok", "suspect", "suspect", "slip"]
    assert slipwatch.judge(float("inf"), 0)[0] == "suspect"


def test_a_hold_that_fits_is_logged_whole_and_ok(monkeypatch, tmp_path, rig):
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q))
    row = w.sample()
    assert row is not None
    assert row["status"] == "ok" and row["tilt_deg"] < 0.01
    logged = json.loads((tmp_path / slipwatch.LOG).read_text())
    assert logged["q"] == q.tolist() and len(logged["g"]) == 3


def test_reads_a_leg_off_are_a_slip_after_k_holds(monkeypatch, tmp_path, rig):
    truth = np.zeros(6)
    reads = truth.copy()
    reads[2] += np.radians(15.0)
    w = watcher(monkeypatch, tmp_path, rig, reads, sensor_g(rig, truth))
    got = [(w.sample() or {})["status"] for _ in range(slipwatch.K)]
    assert got == ["suspect"] * (slipwatch.K - 1) + ["slip"] and w.snapshot()["status"] == "slip"


@pytest.mark.parametrize(
    "kw,why", [({"mode": "run"}, "busy: run"), ({"fault": "x"}, "fault: x"), ({"streaming": True}, "stream"), ({"streaming": None}, "no ESP")]
)
def test_a_plate_or_stream_that_is_someone_elses_is_not_read(monkeypatch, tmp_path, rig, kw, why):
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q), **kw)
    assert w.sample() is None and w.last is not None and w.last["skipped"] == why and not (tmp_path / slipwatch.LOG).exists()


def test_a_plate_that_moves_in_the_window_is_not_judged(monkeypatch, tmp_path, rig):
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, lambda st: (setattr(st, "q", q + np.radians(1.0)), sensor_g(rig, q))[1])
    assert w.sample() is None and w.last is not None and w.last["skipped"] == "moved"


def test_the_verb_arms_and_disarms(monkeypatch, tmp_path, rig):
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q))
    live = SimpleNamespace(slip=w)
    assert slipwatch.verb(live, {"on": False})["on"] is False and slipwatch.verb(live, {"on": True})["on"] is True
    with pytest.raises(ValueError, match="no ESP IMU watcher"):
        slipwatch.verb(SimpleNamespace(slip=None), {"on": True})
