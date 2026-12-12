"""calrun.adopt (host/calrun/caladopt.py): the hub stores a measurement the system made; a record that did not pass is refused."""

from __future__ import annotations

import json

import numpy as np
import pytest

from core import paths
from host.cal import imucal
from host.cal.calstore import CalStore
from host.calrun import caladopt

LEVEL = {"level_deg": [0.4, -1.6], "level_sd_deg": [0.05, 0.05], "k": [1.0, 1.0, 1.0], "bias_g": [0.02, 0.0, 0.14], "why": []}


def _write(path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))


def test_a_passed_record_is_stored_and_a_failed_one_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    store.update(imucal.ACTOR, "a mount", lambda d: d.update({imucal.KEY: {"A": np.eye(3).tolist(), "level_rad": [0.0, 0.0]}}), create=True)
    _write(paths.imu_dir("lv") / "level.json", LEVEL)
    _write(paths.board_dir() / "lp" / "latency.json", {"verdict": "PASS", "tau": 0.02, "sd": 0.001, "n": 40})
    assert "base level +0.40° -1.60°" in caladopt.adopt(store, "level", "lv", None, "test")
    assert "20.0" in caladopt.adopt(store, "latency", "lp", None, "test")
    doc = store.read()
    assert np.allclose(np.degrees(doc[imucal.KEY]["level_rad"]), LEVEL["level_deg"]) and doc[imucal.KEY]["A"] == np.eye(3).tolist()
    assert doc["latency"]["tau_use"] == 0.02
    _write(paths.imu_dir("bad") / "level.json", LEVEL | {"why": ["the two halves' levels differ"]})
    for kind, name in (("level", "bad"), ("latency", "nowhere")):
        with pytest.raises(ValueError):
            caladopt.adopt(store, kind, name, None, "test")
    assert store.read() == doc
