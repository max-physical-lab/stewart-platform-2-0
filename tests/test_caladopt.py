"""calrun.adopt (host/calrun/caladopt.py): the hub stores a measurement the system made; a record that did not pass is refused."""

from __future__ import annotations

import json

import numpy as np
import pytest

from core import paths
from host.cal import imucal
from host.cal.calstore import CalStore
from host.calrun import caladopt
from host.link import calmodel
from tests.calfixtures import GOOD, seed_cal

LEVEL = {
    "level_deg": [0.4, -1.6],
    "level_sd_deg": [0.05, 0.05],
    "k": [1.0, 1.0, 1.0],
    "bias_g": [0.02, 0.0, 0.14],
    "why": [],
}


def _write(path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))


def _header(name: str, store: CalStore, **changed) -> dict:
    """The record's header file: the store the level was fitted through (what `imurec level` keeps), `changed` keys differing from the store's now."""
    doc = store.read() | changed
    _write(paths.imu_dir(name) / "header.json", {"store": doc})
    return doc


def test_a_passed_record_is_stored_and_a_failed_one_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    store.update(
        imucal.ACTOR,
        "a mount",
        lambda d: d.update({imucal.KEY: {"A": np.eye(3).tolist(), "level_rad": [0.0, 0.0]}}),
        create=True,
    )
    _write(paths.imu_dir("lv") / "level.json", LEVEL)
    _header("lv", store)
    _write(paths.board_dir() / "lp" / "latency.json", {"verdict": "PASS", "tau": 0.02, "sd": 0.001, "n": 40})
    assert "base level +0.40° -1.60°" in caladopt.adopt(store, "level", "lv", None, "test")
    assert "20.0" in caladopt.adopt(store, "latency", "lp", None, "test")
    doc = store.read()
    assert (
        np.allclose(np.degrees(doc[imucal.KEY]["level_rad"]), LEVEL["level_deg"])
        and doc[imucal.KEY]["A"] == np.eye(3).tolist()
    )
    assert doc["latency"]["tau_use"] == 0.02
    _write(
        paths.board_dir() / "lb" / "latency.json",
        {"verdict": "PASS", "tau": 0.012, "sd": 0.001, "n": 40, "profile": "ball"},
    )
    assert "ball stamp lag 12.0" in caladopt.adopt(store, "latency", "lb", None, "test")
    caladopt.adopt(store, "latency", "lp", None, "test")  # a board measurement leaves the ball's
    doc = store.read()
    assert doc["latency"]["tau_use"] == 0.02 and doc["latency"]["ball"]["tau_use"] == 0.012
    _write(paths.imu_dir("bad") / "level.json", LEVEL | {"why": ["the two halves' levels differ"]})
    for kind, name in (("level", "bad"), ("latency", "nowhere")):
        with pytest.raises(ValueError):
            caladopt.adopt(store, kind, name, None, "test")
    assert store.read() == doc


def _store(tmp_path, monkeypatch, *, mount: bool = True) -> CalStore:
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    if mount:
        store.update(
            imucal.ACTOR,
            "a mount",
            lambda d: d.update({imucal.KEY: {"A": np.eye(3).tolist(), "level_rad": [0.0, 0.0]}}),
            create=True,
        )
    else:
        seed_cal(calmodel.validate(GOOD), tmp_path / "calibration.json")
    return store


def test_a_lamp_measurement_that_said_stop_is_refused_though_its_numbers_are_there(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    _write(
        paths.board_dir() / "ls" / "latency.json",
        {"verdict": "STOP: the lamp was not seen", "tau": 0.02, "sd": 0.001, "n": 40},
    )
    before = store.read()
    with pytest.raises(ValueError, match="STOP"):
        caladopt.adopt(store, "latency", "ls", None, "test")
    assert store.read() == before and "latency" not in before


def test_a_level_needs_the_mount_it_is_stored_in_and_an_imu_record_needs_its_gate(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch, mount=False)
    _write(paths.imu_dir("lv") / "level.json", LEVEL)
    _header("lv", store)
    with pytest.raises(ValueError, match="identify the mount first"):
        caladopt.adopt(store, "level", "lv", None, "test")
    _write(paths.imu_dir("id") / "identity.json", {"gate": {"pass": False, "why": ["the gyro fit is loose"]}})
    with pytest.raises(ValueError, match="gyro fit is loose"):
        caladopt.adopt(store, "imu", "id", None, "test")
    assert imucal.KEY not in store.read()


def test_a_level_fitted_through_other_zeros_or_another_mount_is_refused_and_names_the_rev(tmp_path, monkeypatch):
    """#817: the level is a lean measured through the zeros and the mount of the record's day; adopting it after either moved applies it to a state it was not
    measured in, and the adoption itself restarts the freshness clock, so nothing would ever flag it."""
    store = _store(tmp_path, monkeypatch)
    _write(paths.imu_dir("lv") / "level.json", LEVEL)
    before = store.read()
    _header("lv", store, zero=[0.01] * 6, rev=3)  # (the record's day: other zeros)
    with pytest.raises(ValueError, match=r"rev 3.*zero changed since \(now rev \d+\)"):
        caladopt.adopt(store, "level", "lv", None, "test")
    _header("lv", store, imu={**before[imucal.KEY], "A": (np.eye(3) * 0.9).tolist()})  # (another mount)
    with pytest.raises(ValueError, match="imu mount changed since"):
        caladopt.adopt(store, "level", "lv", None, "test")
    assert store.read() == before
    (paths.imu_dir("lv") / "header.json").unlink()
    with pytest.raises(ValueError, match="cannot say what it was fitted through"):
        caladopt.adopt(store, "level", "lv", None, "test")
    assert store.read() == before


def _identity(gate_pass: bool = True) -> dict:
    """An identity record with the fields adopt stores; its numbers are placeholders, the test is about where r_mm comes from."""
    return {
        "gate": {"pass": gate_pass, "why": [] if gate_pass else ["the gyro fit is loose"]},
        "gyro": {
            "A": np.eye(3).tolist(),
            "k": [1.0, 1.0, 1.0],
            "bias_dps": [0.0, 0.0, 0.0],
            "tau_ms": 20.0,
            "rms_dps": 0.1,
        },
        "static": {
            "k": [1.0, 1.0, 1.0],
            "bias_g": [0.0, 0.0, 0.0],
            "level_deg": [0.4, -1.6],
            "tilt_vs_encoders_rms_deg": 0.2,
            "sd_with_mount": {"level_deg": [0.05, 0.05]},
        },
        "lean": {
            "board_deg": {"about_plate_x": 0.0, "about_plate_y": 0.0, "about_plate_z": 0.0},
            "board_sd_deg": [0.1, 0.1, 0.1],
            "normal_lean_deg": 0.0,
            "total_deg": 0.0,
            "base_level_deg": [0.4, -1.6],
            "base_level_sd_deg": [0.05, 0.05],
        },
        "runs": [{}, {}, {}],
        "stills": 12,
    }


def test_an_imu_adoption_takes_the_lever_arm_from_the_campaigns_report(tmp_path, monkeypatch):
    """The tilt watch's motion term needs r_mm: the lever fit lives in the campaign's report.json (imuana NAME), so adopt reads it there."""
    store = _store(tmp_path, monkeypatch)
    _write(paths.imu_dir("id") / "identity.json", _identity())
    _write(paths.imu_dir("id") / "report.json", {"lever": {"r_mm": [12.0, -8.0, 3.0]}})
    caladopt.adopt(store, "imu", "id", None, "test")
    assert store.read()[imucal.KEY]["r_mm"] == [12.0, -8.0, 3.0]


def test_an_imu_adoption_without_a_report_keeps_the_stored_lever_arm(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    store.update(imucal.ACTOR, "a stored lever", lambda d: d[imucal.KEY].update({"r_mm": [1.0, 2.0, 3.0]}))
    _write(paths.imu_dir("id") / "identity.json", _identity())
    caladopt.adopt(store, "imu", "id", None, "test")
    assert store.read()[imucal.KEY]["r_mm"] == [1.0, 2.0, 3.0]


def test_an_imu_adoption_that_fails_its_gate_stores_nothing_even_with_a_report(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    before = store.read()
    _write(paths.imu_dir("id") / "identity.json", _identity(gate_pass=False))
    _write(paths.imu_dir("id") / "report.json", {"lever": {"r_mm": [12.0, -8.0, 3.0]}})
    with pytest.raises(ValueError, match="gyro fit is loose"):
        caladopt.adopt(store, "imu", "id", None, "test")
    assert store.read() == before
