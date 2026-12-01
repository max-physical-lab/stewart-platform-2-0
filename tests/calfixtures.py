"""The calibration file the calibration tests start from: written by calib.save, its path in SP2_CALIBRATION.

One owner for the fixture so each test module keeps only its own data (`write_cal_file` takes the data)."""

from pathlib import Path
from typing import Any

import pytest

from host.cal import calib

GOOD: dict[str, Any] = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
                        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"by": "test"}}


def write_cal_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: dict[str, Any] = GOOD) -> Path:
    """A calibration the store wrote (rev 1 of `data`), with SP2_CALIBRATION pointing at it."""
    path = tmp_path / "calibration.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    calib.save(calib.validate(data), path)
    return path


@pytest.fixture
def cal_file(tmp_path, monkeypatch):
    return write_cal_file(tmp_path, monkeypatch)
