"""host/calrun/slipwatch.py: the slip sentinel holds gravity against the reads at rest, K holds over the floor in a row are a slip, and it never reads while the plate or the ESP's stream is someone else's."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from kin.crank import CrankIK

from host.cal import imucal
from host.calrun import slipsolve, slipwatch
from host.client.digest import digest
from host.sense import imumount as IM
from tests.built import fresh_rig
from tests.livestub import live_stub


@pytest.fixture
def rig():
    r = fresh_rig()
    return CrankIK(r), imucal.ideal(r)


def watcher(monkeypatch, tmp_path, rig, q, g, mode="idle", fault="", streaming=False):
    ik, cal = rig
    status = SimpleNamespace(q=q, state="stopped", fault=fault)
    machine = SimpleNamespace(status=lambda: status, link=None)
    live = live_stub(session=SimpleNamespace(mode=mode, machine=machine, calib=SimpleNamespace(zero_error=np.zeros(6)), host=SimpleNamespace(ik=ik)))
    monkeypatch.setattr(slipwatch, "store", lambda s: SimpleNamespace(read=lambda: {}, history=lambda: []))
    monkeypatch.setattr(slipwatch.imucal, "of", lambda doc: cal)
    monkeypatch.setattr(slipwatch.imuturn, "gravity", lambda m, c, between=None: (between and between(), g(status) if callable(g) else g)[1])
    monkeypatch.setattr(slipwatch.realesp, "streaming", lambda m: streaming)
    w = slipwatch.SlipWatch(live, tmp_path)
    w.set(True)
    return w


def sensor_g(rig, q):
    ik, cal = rig
    return np.linalg.inv(cal.A) @ imucal.plate_vertical(ik, cal.up, q)  # what the sensor feels at the truth `q`


def test_the_streak_makes_a_slip_only_after_k_holds():
    streak, out = 0, []
    for tilt in (0.3, 2.0, 2.0, 0.4, 2.0, 2.0, 2.0):
        status, streak = slipwatch.judge(tilt, streak)
        out.append(status)
    assert out == ["ok", "suspect", "suspect", "ok", "suspect", "suspect", "slip"]
    # reads that close no pose are no slip and no hold over the floor: the streak neither grows nor resets (#543)
    assert slipwatch.judge(float("inf"), 0) == ("unclosed", 0)
    assert slipwatch.judge(float("inf"), 2) == ("unclosed", 2)
    assert slipwatch.judge(2.0, slipwatch.judge(float("inf"), 2)[1])[0] == "slip"


def test_a_hold_that_fits_is_logged_whole_and_ok(monkeypatch, tmp_path, rig):
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q))
    row = w.sample()
    assert row is not None
    assert row["status"] == "ok" and row["tilt_deg"] < 0.01
    logged = json.loads((tmp_path / slipwatch.LOG).read_text())
    assert logged["q"] == q.tolist() and len(logged["g"]) == 3


@pytest.mark.parametrize(("source", "status"), [("vision", "stale"), ("slip", "ok")])
def test_zeros_changed_after_the_imu_was_measured_are_not_judged_unless_the_imu_wrote_them(monkeypatch, tmp_path, rig, source, status):
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q))
    past = [SimpleNamespace(rev=1, actor="a", keys=("imu",), source=""), SimpleNamespace(rev=2, actor="b", keys=("zero",), source=source)]
    monkeypatch.setattr(slipwatch, "store", lambda s: SimpleNamespace(read=lambda: {}, history=lambda: past))
    row = w.sample()
    assert w.status == status
    assert (row is None) == (status == "stale")
    assert w.snapshot().get("next") == (slipwatch.REMEASURE if status == "stale" else None)


def test_reads_a_leg_off_are_a_slip_after_k_holds(monkeypatch, tmp_path, rig):
    truth = np.zeros(6)
    reads = truth.copy()
    reads[2] += np.radians(15.0)
    w = watcher(monkeypatch, tmp_path, rig, reads, sensor_g(rig, truth))
    got = [(w.sample() or {})["status"] for _ in range(slipwatch.K)]
    assert got == ["suspect"] * (slipwatch.K - 1) + ["slip"] and w.snapshot()["status"] == "slip"
    assert w.snapshot()["next"] == slipwatch.CORRECT
    said = digest(
        {
            "t": 0,
            "mode": "idle",
            "driver": None,
            "cal": {"slip": w.snapshot()},
            "host": {"mode": "idle", "pose": [0.0] * 6, "power": {"state": "off", "drives": ["off"] * 6, "fault": None}},
        }
    )
    assert said["slip"]["status"] == "slip" and said["slip"]["next"] == slipwatch.CORRECT and said["slip"]["tilt_deg"] > slipsolve.CLEAN_DEG


def test_armed_from_the_start_and_a_suspect_is_looked_at_again_soon(tmp_path):
    w = slipwatch.SlipWatch(SimpleNamespace(), tmp_path)
    assert w.on and w.period() == slipwatch.POLL_S and "next" not in w.snapshot()
    w.status = "suspect"
    assert w.period() == slipwatch.CONFIRM_S < slipwatch.POLL_S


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
    live = live_stub(slip=w)
    assert slipwatch.verb(live, {"on": False})["on"] is False and slipwatch.verb(live, {"on": True})["on"] is True
    with pytest.raises(ValueError, match="no ESP IMU watcher"):
        slipwatch.verb(SimpleNamespace(slip=None), {"on": True})


def test_a_hold_is_skipped_when_a_recording_is_turning_the_stream_on(monkeypatch, tmp_path, rig):
    """#541: the sentinel and a recording's start share the stream's gate; one holding it makes the other wait or skip, never turn the stream off under it."""
    import threading

    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q))
    gate = threading.Lock()
    monkeypatch.setattr(slipwatch.realesp, "stream_gate", lambda m: gate)
    gate.acquire()  # (a recording's start in progress)
    assert w.sample() is None and w.last is not None and w.last["skipped"] == "stream"
    gate.release()
    assert w.sample() is not None and gate.acquire(blocking=False)  # (taken for the read, given back after)


def test_a_plate_that_moves_and_comes_back_inside_the_window_is_not_judged(monkeypatch, tmp_path, rig):
    """#541: the window's two ends agree, a look between does not: the plate moved."""
    q = np.zeros(6)
    looks = iter([q + np.radians(1.0), q])
    w = watcher(monkeypatch, tmp_path, rig, q, lambda st: sensor_g(rig, q))
    status = w.live.session.machine.status()
    base = slipwatch.imuturn.gravity

    def gravity(m, c, between=None):
        status.q = next(looks)  # (the look between reads: away; the end: back)
        if between:
            between()
        status.q = q
        return base(m, c)

    monkeypatch.setattr(slipwatch.imuturn, "gravity", gravity)
    assert w.sample() is None and w.last is not None and w.last["skipped"] == "moved"


def test_claim_tilts_hold_the_reads_and_the_claimed_pose_against_gravity(monkeypatch, tmp_path, rig):
    """The camera's claim (#585): the reads fit gravity, the reads plus a 15° leg-2 offset do not; nothing is logged or judged."""
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q))
    claim = np.array([0, 0, 15.0, 0, 0, 0])
    tilts = w.claim_tilts(claim)
    assert tilts is not None
    reads, claimed = tilts
    assert reads < 0.01 and claimed > 3.0
    assert w.status == "ok" and w.streak == 0 and not (tmp_path / slipwatch.LOG).exists()
    assert w.claim_tilts(np.zeros(6)) is not None
    busy = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q), mode="run")
    assert busy.claim_tilts(claim) is None  # (anything driving owns the plate: the claim stands unjudged)


def test_a_second_claim_is_answered_from_the_window_while_its_stream_still_reads_as_running(monkeypatch, tmp_path, rig):
    """REAL 12-13: a board lifted off the plate claimed by legs [0, 1], was denied, and claimed by legs [0, 1, 4, 5] within the second in which
    the sentinel's own stream still read as running: no hold, so it tripped. The window stands while the reads do and for REUSE_S."""
    q = np.zeros(6)
    w = watcher(monkeypatch, tmp_path, rig, q, sensor_g(rig, q))
    now = [100.0]
    monkeypatch.setattr(slipwatch, "time", SimpleNamespace(monotonic=lambda: now[0], time=lambda: now[0]))
    claim = np.array([0, 0, 15.0, 0, 0, 0])
    first = w.claim_tilts(claim)
    monkeypatch.setattr(slipwatch.realesp, "streaming", lambda m: True)
    assert w.claim_tilts(claim) == pytest.approx(first)
    status = w.live.session.machine.status()
    status.q = q + np.radians(1.0)  # (the reads moved: the window says nothing about this pose)
    assert w.claim_tilts(claim) is None
    status.q = q
    now[0] += slipwatch.REUSE_S + 0.1
    assert w.claim_tilts(claim) is None


@pytest.mark.parametrize("tilt,slip,seen", [(0, 5.0, True), (5, 5.0, True), (10, 5.0, False), (15, 5.0, False), (20, 5.0, False), (20, 22.5, True)])
def test_the_sentinels_floor_for_a_one_leg_slip_rises_with_the_plates_tilt(rig, tilt, slip, seen):
    """#543: the tolerance grows with the measured tilt (Obs.weight), so the same slip shows less: 5° is 2.2° level and 0.4° at 20° (the docstring's numbers)."""
    from space.scene import home_pose

    ik, cal = rig
    pose = home_pose().copy()
    pose[3] = tilt
    truth, ok = ik.reach(pose)
    assert ok.all()
    g = imucal.plate_vertical(ik, cal.up, truth)  # (the plate-frame vertical: what `Obs.of` makes from the sensor's reading)
    resid = []
    for leg in range(6):
        reads = truth.copy()
        reads[leg] += np.radians(slip)
        resid.append(slipsolve.tilt_rms(ik, cal, [slipsolve.Obs(reads, g)]))
    assert (min(resid) > slipsolve.CLEAN_DEG) is seen, resid
    if tilt == 0:
        assert min(resid) >= 1.7


def test_rest_tilt_holds_one_window_off_the_wire_against_the_calibrated_reads(monkeypatch, rig):
    """The reader the whole-turn recovery shares with the sentinel (#721): the ESP's sample lines, the IMU calibration, the reads plus the zero error."""
    truth, zero = np.zeros(6), np.array([0.1, 0, 0, 0, 0, 0])
    x, y, z = np.round(sensor_g(rig, truth) / IM.RANGE.g_per_count).astype(int)
    lines = [{"text": f"imu {x} {y} {z} 0 0 0 0 {1000 * k:07d}"} for k in range(100)]
    status = SimpleNamespace(q=truth - zero)  # (G474 frame: the calibrated reads are these plus the zero error)
    machine = SimpleNamespace(status=lambda: status, link=None, esp=lambda cmd, wait=None: {"lines": lines})
    s = SimpleNamespace(machine=machine, calib=SimpleNamespace(zero_error=zero), host=SimpleNamespace(ik=rig[0]))
    monkeypatch.setattr(slipwatch, "store", lambda s: SimpleNamespace(read=lambda: {}))
    monkeypatch.setattr(slipwatch.imucal, "of", lambda doc: rig[1])
    monkeypatch.setattr(slipwatch.realesp, "streaming", lambda m: False)
    fits = slipwatch.rest_tilt(s)
    status.q = status.q + np.array([0, 0, np.radians(15.0), 0, 0, 0])
    off = slipwatch.rest_tilt(s)
    assert fits is not None and off is not None and fits < 0.1 < slipsolve.CLEAN_DEG < off, (fits, off)
    monkeypatch.setattr(slipwatch.realesp, "streaming", lambda m: True)
    assert slipwatch.rest_tilt(s) is None  # the stream is someone else's: no window, no verdict
