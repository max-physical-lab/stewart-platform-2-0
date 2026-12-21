"""What a Calibrate proves of the zeros (host/camera/visioncal.py _proof, split from tests/test_visioncal.py by the module-size
ratchet): a check that raises is reported in the check result, never lost beside an ok calibrate."""

import json
import time

import pytest

from host.calrun import zerocheck
from host.cal.calstore import CalStore
from host.camera import visionzero
from host.camera.visioncal import VisionCal
from tests.test_visioncal import _CountingJudge, _live


@pytest.fixture
def store(tmp_path):
    p = tmp_path / "calibration.json"
    p.write_text(json.dumps({"version": 1, "rev": 1, "board": {"model": {"cam": [0] * 6}}}))
    assert CalStore(p).read()["board"]["model"]
    return p


def test_a_check_that_raises_is_reported_in_the_check_result(store, tmp_path, monkeypatch):
    """#1690 round 3: _proof runs the zero check after an off-home calibrate. A non-ValueError escaping zerocheck.run (a malformed row past
    plate_of's ValueError catch) must land in the check result the snapshot serves — ok=False, the failure named (rule 13) — not vanish
    with check=None beside an ok calibrate result."""
    monkeypatch.setattr(
        visionzero,
        "calibrate",
        lambda vc, issuer=None, epoch=None: {"ok": True, "msg": "whole turns written", "by": "board", "near": False},
    )

    def boom(_vc):
        raise RuntimeError("plate exploded (test)")

    monkeypatch.setattr(zerocheck, "run", boom)
    vc = VisionCal(_live(), {}, store_path=str(store), log_dir=tmp_path, worker=_CountingJudge())
    vc.start()
    try:
        vc.calibrate()
        deadline = time.monotonic() + 5
        while vc.check is None and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        vc.stop()
    assert (
        vc.result is not None and vc.result["ok"] is True
    )  # (the calibrate passed; the failure is the check's, reported there)
    assert vc.check is not None and vc.check["ok"] is False
    assert "RuntimeError" in vc.check["msg"] and "plate exploded (test)" in vc.check["msg"]
