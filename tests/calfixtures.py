"""The calibration file the calibration tests start from: written through the store (CalStore.update), its path in SP2_CALIBRATION.

One owner for the fixture and for seeding a file, so each test module keeps only its own data (`write_cal_file` takes the data)."""

from types import SimpleNamespace

from pathlib import Path
from typing import Any

import pytest

from host.link import calmodel
from host.cal.calstore import CalStore
from tests.livestub import live_stub

GOOD: dict[str, Any] = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}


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


def check_vc(s):
    """The vision thread's surface zerocheck.run uses: the session's live, and its slip guard (whose lock the check's clear takes)."""

    from host.calrun.slipguard import SlipGuard

    live = live_stub(session=s, stops=SimpleNamespace(epoch=0, came_since=lambda _epoch: False))
    return SimpleNamespace(live=live, slip=SlipGuard(live), stopping=lambda: False)


def trusted_row(s) -> dict:
    """A trusted still that reads every leg on the camera (zero error) with its plate at home: what host/camera/visioncal.py gives the zero
    check. The raw crank read is taken at another pose than the re-zero's own (a read the same as it would only agree with itself). Trust needs
    the accuracy the check verifies, which needs a still near home (zerocheck._accuracy_refusal)."""
    import numpy as np

    from host.calrun import calreads, zerocheck
    from space.scene import home_pose

    pose = (zerocheck.pending(calreads.store(s).read()) or {}).get("pose_deg")
    return {
        "e_deg": [0.0] * 6,
        "ok": True,
        "trusted": True,
        "read_deg": [x + 3.0 for x in pose] if pose is not None else [3.0] * 6,
        "plate": np.asarray(home_pose(), float).tolist(),
    }


def verify_zeros(s) -> None:
    """The zeros check (host/calrun/zerocheck.py run) after a re-zero, on a trusted still that reads the emulator's zeros as true: the
    emulator's reads are the truth a rezero makes (the camera's error is 0 on the emulator). Enable is refused until this runs."""
    from unittest import mock

    from host.calrun import zerocheck

    with mock.patch.object(zerocheck, "trusted_still", lambda vc, label: trusted_row(s)):
        out = zerocheck.run(check_vc(s))
    assert out["ok"], out


def board_calibrated(s) -> None:
    """The board vision calibration has run on this machine: its zeros trusted by the write a successful calibration makes
    (host/calrun/zerostate.py). Unlike `verify_zeros` it needs no doubted record: a re-zero that changes nothing writes none."""
    from host.calrun import zerostate

    out = zerostate.trust_by_vision(check_vc(s))
    assert out["ok"], out
