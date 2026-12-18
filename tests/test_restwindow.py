"""host/calrun/restwindow.py: the plate IMU's still window is refused, never guessed. The stream's gate and the stillness across the window (#541) are the
window's (a stream that is running is listened to, not refused: tests/test_imu_stream_share.py); the tilt of the calibrated reads against the plate's gravity is the look's (#543: the floor for a one-leg slip rises with the plate's tilt);
the camera's claim (SlipGuard.imu_tilts, #585) is judged against the same window and holds it for REUSE_S while the stream reads as running."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np
import pytest
from kin.crank import CrankIK

from host.cal import imucal
from host.calrun import restwindow, slipguard as SG, slipsolve
from host.machine import espaux
from host.session.basicmodes import Hold
from host.sense import imumount as IM
from tests.built import fresh_rig
from tests.livestub import live_stub


@pytest.fixture
def rig():
    r = fresh_rig()
    return CrankIK(r), imucal.ideal(r)


def sensor_g(rig, q):
    ik, cal = rig
    return np.linalg.inv(cal.A) @ imucal.plate_vertical(ik, cal.up, q)  # what the sensor feels at the truth `q`


def plate(monkeypatch, rig, q_reported, g_reads, mode="idle"):
    """A live whose session reads `q_reported` and whose IMU reads `g_reads` (both calibrated by the stored IMU calibration, which is `rig`'s)."""
    ik, cal = rig
    status = SimpleNamespace(q=np.asarray(q_reported, float), state="stopped", fault="")
    machine = SimpleNamespace(status=lambda: status, link=None)
    session = SimpleNamespace(
        mode=mode,
        machine=machine,
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        host=SimpleNamespace(ik=ik, cad=ik, mode=SimpleNamespace() if mode == "run" else Hold(label=mode)),
    )
    monkeypatch.setattr(restwindow, "store", lambda s: SimpleNamespace(read=lambda: {}))
    monkeypatch.setattr(restwindow.imucal, "of", lambda doc: cal)
    monkeypatch.setattr(restwindow.imucal, "stale", lambda history: False)
    monkeypatch.setattr(
        restwindow.imuturn, "gravity", lambda m, c, between=None: (between and between(), np.asarray(g_reads, float))[1]
    )
    monkeypatch.setattr(espaux, "streaming", lambda m: False)
    monkeypatch.setattr(espaux, "stream_gate", lambda m: None)
    monkeypatch.setattr(SG.calreads, "store", lambda s: SimpleNamespace(history=lambda: []))
    return live_stub(session=session), status


@pytest.mark.parametrize(
    "tilt,slip,seen",
    [(0, 5.0, True), (5, 5.0, True), (10, 5.0, False), (15, 5.0, False), (20, 5.0, False), (20, 22.5, True)],
)
def test_the_tilt_floor_for_a_one_leg_slip_rises_with_the_plates_tilt(rig, tilt, slip, seen):
    """#543: the tolerance grows with the measured tilt (Obs.weight), so the same slip shows less: 5° is 2.2° level and 0.4° at 20° (the docstring's numbers)."""
    from space.scene import home_pose

    ik, cal = rig
    pose = home_pose().copy()
    pose[3] = tilt
    truth, ok = ik.reach(pose)
    assert ok.all()
    g = imucal.plate_vertical(
        ik, cal.up, truth
    )  # (the plate-frame vertical: what `Obs.of` makes from the sensor's reading)
    resid = []
    for leg in range(6):
        reads = truth.copy()
        reads[leg] += np.radians(slip)
        resid.append(slipsolve.tilt_rms(ik, cal, [slipsolve.Obs(reads, g)]))
    assert (min(resid) > slipsolve.CLEAN_DEG) is seen, resid
    if tilt == 0:
        assert min(resid) >= 1.7


def test_rest_tilt_holds_one_window_off_the_wire_against_the_calibrated_reads(monkeypatch, rig):
    """The reader the whole-turn recovery shares with the tilt watch (#721): the ESP's sample lines, the IMU calibration, the reads plus the zero error."""
    truth, zero = np.zeros(6), np.array([0.1, 0, 0, 0, 0, 0])
    x, y, z = np.round(sensor_g(rig, truth) / IM.RANGE.g_per_count).astype(int)
    lines = [{"text": f"imu {x} {y} {z} 0 0 0 0 {1000 * k:07d}"} for k in range(100)]
    status = SimpleNamespace(q=truth - zero)  # (G474 frame: the calibrated reads are these plus the zero error)
    machine = SimpleNamespace(status=lambda: status, link=None, esp=lambda cmd, wait=None: {"lines": lines})
    s = SimpleNamespace(
        machine=machine, calib=SimpleNamespace(zero_error=zero), host=SimpleNamespace(ik=rig[0], cad=rig[0])
    )
    monkeypatch.setattr(restwindow, "store", lambda s: SimpleNamespace(read=lambda: {}))
    monkeypatch.setattr(restwindow.imucal, "of", lambda doc: rig[1])
    monkeypatch.setattr(espaux, "stream_gate", lambda m: None)
    monkeypatch.setattr(espaux, "streaming", lambda m: False)
    fits = restwindow.rest_tilt(s)
    status.q = status.q + np.array([0, 0, np.radians(15.0), 0, 0, 0])
    off = restwindow.rest_tilt(s)
    assert fits is not None and off is not None and fits < 0.1 < slipsolve.CLEAN_DEG < off, (fits, off)


def test_a_window_refused_while_a_recording_holds_the_stream_gate(monkeypatch, rig):
    """#541: a recording's start holds the stream's gate; the window waits for no one and reads nothing."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, rig, q, sensor_g(rig, q))
    gate = threading.Lock()
    monkeypatch.setattr(espaux, "stream_gate", lambda m: gate)
    gate.acquire()
    assert restwindow.still_read(live.session, status, lambda between: "x") == "stream"
    gate.release()
    got = restwindow.still_read(live.session, status, lambda between: "x")
    assert isinstance(got, tuple) and got[0] == "x" and np.allclose(got[1], q)  # (the read, and the pose after it)
    assert gate.acquire(blocking=False)  # (taken for the read, given back after)
    gate.release()


def test_a_move_and_back_inside_the_window_is_seen_at_the_reads_between(monkeypatch, rig):
    """#541: the window's two ends agree, a read between them does not: the plate moved."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, rig, q, sensor_g(rig, q))

    def read(between):
        status.q = q + np.radians(1.0)
        between()  # (a read between: away)
        status.q = q  # (back before the window ends)
        return "x"

    assert restwindow.still_read(live.session, status, read) == "moved"


def test_the_claim_is_judged_against_the_gravity_at_rest_the_reads_fit_and_the_claimed_pose_does_not(monkeypatch, rig):
    q = np.zeros(6)
    live, _ = plate(monkeypatch, rig, q, sensor_g(rig, q))
    tilts = SG.SlipGuard(live).imu_tilts(np.array([0, 0, 15.0, 0, 0, 0]))
    assert tilts is not None
    reads, claimed = tilts
    assert reads < 0.01 and claimed > 3.0


def test_a_claim_while_anything_drives_is_unjudged(monkeypatch, rig):
    q = np.zeros(6)
    live, _ = plate(monkeypatch, rig, q, sensor_g(rig, q), mode="run")
    assert (
        SG.SlipGuard(live).imu_tilts(np.array([0, 0, 15.0, 0, 0, 0])) is None
    )  # (anything driving owns the plate: the claim stands unjudged)


def test_a_second_claim_is_answered_from_the_window_while_its_stream_still_reads_as_running(monkeypatch, rig):
    """REAL 12-13: a board lifted off the plate claimed by legs [0, 1], was denied, and claimed by legs [0, 1, 4, 5] within the second in which
    the stream still read as running: no hold, so it tripped. The window stands while the reads do and for REUSE_S."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, rig, q, sensor_g(rig, q))
    now = [100.0]
    monkeypatch.setattr(SG, "time", SimpleNamespace(monotonic=lambda: now[0]))
    guard = SG.SlipGuard(live)
    claim = np.array([0, 0, 15.0, 0, 0, 0])
    first = guard.imu_tilts(claim)
    assert first is not None
    monkeypatch.setattr(espaux, "streaming", lambda m: True)
    assert guard.imu_tilts(claim) == pytest.approx(first)
    status.q = q + np.radians(1.0)  # (the reads moved: the window says nothing about this pose)
    assert guard.imu_tilts(claim) is None
    status.q = q
    now[0] += restwindow.REUSE_S + 0.1
    assert guard.imu_tilts(claim) is None


@pytest.mark.parametrize("label", ["idle", "move", "script", "balance"])
def test_a_powered_hold_left_by_a_run_is_at_rest_for_the_claims_window(monkeypatch, rig, label):
    """#1084: every run ends holding, its hold labelled by the run; the claim is judged there as at an idle one: a new window, and the last one
    reused while the stream reads as running."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, rig, q, sensor_g(rig, q), mode=label)
    status.state = "on"
    monkeypatch.setattr(SG, "time", SimpleNamespace(monotonic=lambda: 100.0))  # (both asks within REUSE_S)
    guard, claim = SG.SlipGuard(live), np.array([0, 0, 15.0, 0, 0, 0])
    assert guard.imu_tilts(claim) is not None, "a new window"
    monkeypatch.setattr(espaux, "streaming", lambda m: True)
    assert guard.imu_tilts(claim) is not None, "the last window"


def test_a_g474_with_no_esp_behind_it_is_no_window_not_an_error(monkeypatch, rig):
    """#1295: a G474 with no ESP on its USART3 (the emulator's crude plant; a firmware without the link) refuses the first line in its own words
    (espaux.NO_ESP). That is "no ESP", as when there is no link at all, so the zeros' cross-check leaves the camera alone
    (host/calrun/imucross.py UNAVAILABLE). Any other refusal still raises. The stream's gate is given back either way."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, rig, q, sensor_g(rig, q))
    gate = threading.Lock()
    monkeypatch.setattr(espaux, "stream_gate", lambda m: gate)

    def refused(error: type[ValueError], words: str):
        def read(between):
            raise error(f"esp: {words}")

        return read

    assert restwindow.still_read(live.session, status, refused(espaux.NoEsp, espaux.NO_ESP)) == "no ESP"
    assert gate.acquire(blocking=False)
    gate.release()
    with pytest.raises(ValueError, match=espaux.FULL):
        restwindow.still_read(live.session, status, refused(espaux.Full, f"the ESP link's {espaux.FULL}"))
    assert gate.acquire(blocking=False)
    gate.release()
