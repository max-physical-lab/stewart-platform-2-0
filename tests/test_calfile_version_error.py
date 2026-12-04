"""#239, #312: a bring-up calibration file that fails the check says the real cause: a version this code does not read, a missing `steps` key
(not 'version 1, this code reads 1' for a file of the right version that lacks its steps), or a stated kind other than the run's (none stated: none claimed)."""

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


def test_a_file_without_a_kind_opens_and_a_stated_other_kind_is_refused(tmp_path):
    """#312: the host's calibration file (calstore's writers) carries no `kind`; cal.next and Balance readiness open it as real."""
    p = tmp_path / "cal.json"
    _write(p, {"version": CALIB_VERSION, "meta": {}, "steps": {}, "seq": 0})
    assert CalFile(p, "real").data.get("kind") is None
    _write(p, {"version": CALIB_VERSION, "kind": "sim", "meta": {}, "steps": {}, "seq": 0})
    with pytest.raises(ValueError, match="is a sim calibration, this is a --real run"):
        CalFile(p, "real")
