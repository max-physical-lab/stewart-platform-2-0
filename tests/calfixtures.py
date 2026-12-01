"""The calibration file the calibration tests start from: written through the store (CalStore.update), its path in SP2_CALIBRATION.

One owner for the fixture and for seeding a file, so each test module keeps only its own data (`write_cal_file` takes the data)."""

from pathlib import Path
from typing import Any

import pytest

from host.link import calmodel
from host.cal.calstore import CalStore

GOOD: dict[str, Any] = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
                        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"by": "test"}}


def seed_cal(c: calmodel.Calib, path) -> Path:
    """Write a whole calibration `c` to `path` as the store's next version (rev 1 on a new file; unchecked, as a Calib built in code)."""
    path = Path(path)
    calmodel.validate(c.to_json())
    CalStore(path).update("host:save", "seed", lambda d: d.update(c.to_json()), create=not path.exists())
    return path


def write_cal_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: dict[str, Any] = GOOD) -> Path:
    """A calibration the store wrote (rev 1 of `data`), with SP2_CALIBRATION pointing at it."""
    path = tmp_path / "calibration.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    return seed_cal(calmodel.validate(data), path)


@pytest.fixture
def cal_file(tmp_path, monkeypatch):
    return write_cal_file(tmp_path, monkeypatch)
