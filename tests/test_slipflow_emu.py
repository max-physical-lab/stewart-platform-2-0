"""host/calrun/slipflow.py on the emulated G474 (its firmware, the host's tick and runtime accel guard): legs read off by a slip (a re-zero here: the
plate stays, the reads move), the plate IMU's gravity made from where the plate really is. zero.apply's slip truth is probed (the drives on, the
cranks moved relative and back) and names the legs and their offsets; the host lives, the drives end stopped."""

import re

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import imuturn as T
from host.cal import imucal
from host.calrun import rezero, slipflow
from host.sense import imumount as IM
from tests.calfixtures import seed_cal
from tests.emufix import crude_session


def slipped(tmp_path, monkeypatch, legs, deg):
    """(session, the true calibrated angles): `legs` read `deg` off the plate's true pose (home); the ESP's IMU feels the true pose."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    s = crude_session()
    s.clock.sleep(5.0)
    seed_cal(s.calib, path)
    ik, axes = s.host.ik, IM.sensor_axes()
    q = np.zeros(6)  # the plate's true cranks: home (the cold emulator rests sagged, outside the task space a probe stays in)
    off = np.zeros(6)
    off[list(legs)] = np.radians(deg)
    rezero.rezero(s, q + off, list(range(6)))  # (the reads say home plus the slip: the plate is where `q` says)
    s.machine.zeros_unverified = None
    gpc = IM.Range(1, 1, 3).g_per_count

    def esp(text, wait=0.5):
        if not text.startswith("imu ") or text in ("imu 0",) or text.startswith("imu cfg"):
            return {"lines": []}
        now = np.asarray(s.machine.status().q, float) + np.asarray(s.calib.zero_error, float)
        c = np.round(T.vertical(ik, now - off, axes) / gpc).astype(int)  # (the plate's true pose: the reads less the slip)
        return {"lines": [{"text": f"imu {c[0]} {c[1]} {c[2]} 0 0 0 0 {1234567 + i:07d}"} for i in range(100)]}

    monkeypatch.setattr(s.machine, "esp", esp, raising=False)
    return s, q


@pytest.mark.parametrize("legs,deg", [((2,), [20.0]), ((4,), [-25.0])])
def test_the_slip_is_named_and_put_back(tmp_path, monkeypatch, legs, deg):
    s, q = slipped(tmp_path, monkeypatch, legs, deg)
    try:
        out = slipflow.truth(s, list(range(6)))
        assert s.runner.failed is None, s.runner.failed
        assert np.abs(out - q).max() < np.radians(1.5), np.degrees(out - q)
        assert s.machine.status().state == "stopped"
    finally:
        s.close()


def test_reads_that_fit_have_nothing_to_correct(tmp_path, monkeypatch):
    s, _ = slipped(tmp_path, monkeypatch, (), [])
    try:
        with pytest.raises(Refused, match="nothing to correct"):
            slipflow.truth(s, list(range(6)))
    finally:
        s.close()


def test_an_imu_calibration_older_than_the_zeros_corrects_nothing(tmp_path, monkeypatch):
    """#789: a slip fitted through an IMU calibration the zeros have moved on from would write zeros that calibration disagrees with."""
    from pathlib import Path
    from types import SimpleNamespace

    from host.cal import calhist
    from host.calrun import calreads

    s, _ = slipped(tmp_path, monkeypatch, (2,), [20.0])
    try:
        real = calreads.store(s)
        past = [calhist.Entry(1, "", "a", "", ("imu",), "", Path("."), None, ""), calhist.Entry(2, "", "b", "", ("zero",), "", Path("."), None, "vision")]
        monkeypatch.setattr(calreads, "store", lambda _s: SimpleNamespace(read=real.read, history=lambda: past))
        with pytest.raises(ValueError, match="older than the zeros"):
            slipflow.truth(s, list(range(6)))
    finally:
        s.close()


def test_two_legs_are_named_in_the_refusal_not_written(tmp_path, monkeypatch):
    s, _ = slipped(tmp_path, monkeypatch, (1, 4), [-25.0, 15.0])
    try:
        with pytest.raises(Refused, match="more than 1 leg is not written|ambiguous"):
            slipflow.truth(s, list(range(6)))
    finally:
        s.close()


def test_a_probe_that_fails_midway_brings_the_plate_back_and_stops_the_drives(tmp_path, monkeypatch):
    """The first probe moves; the second one is refused (a Stop or the host): the plate is not left at a probe pose, the drives end stopped."""
    s, q = slipped(tmp_path, monkeypatch, (2,), [20.0])
    try:
        real, n = slipflow.observe, {"n": 0}

        def observe(s_, cal):  # (the first call is the reads before any probe; the second follows the first probe's move)
            n["n"] += 1
            if n["n"] == 2:
                raise Refused("zero.apply slip: the probe ended (test)")
            return real(s_, cal)

        monkeypatch.setattr(slipflow, "observe", observe)
        before = np.asarray(s.machine.status().q, float)
        with pytest.raises(Refused, match="probe ended"):
            slipflow.truth(s, list(range(6)))
        s.wait("stopped", 10.0)
        assert s.machine.status().state == "stopped"
        assert np.abs(np.asarray(s.machine.status().q, float) - before).max() < np.radians(1.5)
    finally:
        s.close()


def test_the_gyros_hops_name_two_legs_gravity_leaves_to_the_camera(tmp_path, monkeypatch):
    """The plate's rotation between probe poses (yaw included) tells a two-leg slip apart; the refusal then names both legs and their offsets
    (a re-zero is written for one leg at most: APPLY_MAX_LEGS), not 'ambiguous'. The hop is made from the plate's true poses here (the stream's
    stamps and rates are the unit tests of `spin`)."""
    legs, deg = (1, 4), [-25.0, 15.0]
    s, q0 = slipped(tmp_path, monkeypatch, legs, deg)
    try:
        off = np.zeros(6)
        off[list(legs)] = np.radians(deg)
        last = {"q": q0}

        def true_hop(lines, before, after, cal):
            now = np.asarray(s.machine.status().q, float) + np.asarray(s.calib.zero_error, float) - off
            prev, last["q"] = last["q"], now
            return imucal.attitude(s.host.ik, prev).T @ imucal.attitude(s.host.ik, now)

        monkeypatch.setattr(T, "spin", true_hop)
        with pytest.raises(Refused) as e:
            slipflow.truth(s, list(range(6)))
        assert re.search(r"legs \[1, 4\] by \[25\.\d, -15\.\d\]° fit, but more than 1 leg", str(e.value)), str(e.value)
    finally:
        s.close()


def test_the_slip_probe_takes_the_drives_in_through_the_one_wait_the_whole_turn_probe_uses(tmp_path, monkeypatch):
    """#833: both probes come on through `Session.wait_driving` (the machine on AND the host's tick past it), not the machine's status alone."""
    s, _ = slipped(tmp_path, monkeypatch, (2,), [20.0])
    calls = []
    real = type(s).wait_driving
    monkeypatch.setattr(type(s), "wait_driving", lambda self, *a, **k: calls.append(1) or real(self, *a, **k))
    try:
        slipflow.truth(s, list(range(6)))
    finally:
        s.close()
    assert calls
