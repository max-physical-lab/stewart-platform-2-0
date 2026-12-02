"""#239: a bring-up calibration file that fails the check says the real cause: a version this code does not read, or a missing `steps` key
(not 'version 1, this code reads 1' for a file of the right version that lacks its steps)."""

import json

import pytest

from host.cal.calfile import CALIB_VERSION, CalFile


def _write(path, doc) -> None:
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_a_right_version_without_steps_says_the_steps_are_missing(tmp_path):
    p = tmp_path / "cal.json"
    doc = {"version": CALIB_VERSION, "kind": "lens", "meta": {}, "seq": 0}  # no steps key at all
    _write(p, doc)
    with pytest.raises(ValueError, match="no 'steps' key") as e:
        CalFile(p, "lens")
    assert "reads" not in str(e.value), "a file of this code's version is blamed on its version"


def test_a_wrong_version_says_the_version(tmp_path):
    p = tmp_path / "cal.json"
    _write(p, {"version": CALIB_VERSION + 1, "kind": "lens", "meta": {}, "steps": {}, "seq": 0})
    with pytest.raises(ValueError, match=f"this code reads {CALIB_VERSION}") as e:
        CalFile(p, "lens")
    assert "steps" not in str(e.value)
