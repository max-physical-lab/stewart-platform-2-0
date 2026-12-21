"""vision/camd_age.py: the frame-age summary and bound Camd's health() reports."""

import pytest

from tests.test_camd import FakeSrc
from vision import camd_core as camd
from vision.source import Grab
from vision.target import Target


def test_frame_age_runs_from_capture_when_the_driver_stamps_and_names_its_stamp():
    d = camd.Camd(lambda p: FakeSrc(), Target())
    empty = d.health()["frame_age_ms"]
    assert empty["n"] == 0 and empty["p99"] is None and empty["stamp"] is None and empty["upper_bound_ms"] is None
    d.note_frame(Grab(None, 99.98, 99.90, 1), 100.0)  # driver stamp: captured 100 ms before detection
    d.note_frame(Grab(None, 99.99, None, 2), 100.0)  # no driver stamp: receipt 10 ms before, the exposure not in it
    age = d.health()["frame_age_ms"]
    assert age["n"] == 2 and age["stamp"] == "mixed"
    assert age["max"] == pytest.approx(100.0) and age["p50"] == pytest.approx(55.0)
    # mixed is not a driver stamp: the receipt max is only a lower bound, and no upper bound exists while buffering is unmeasured
    assert age["lower_bound_ms"] == pytest.approx(100.0) and age["upper_bound_ms"] is None
    d.stop()


def test_a_host_stamp_gets_an_upper_bound_only_with_buffering_measured():
    assert camd.frame_age_bound("host", 100.0, 4.0, 1000 / 30, None)["upper_bound_ms"] is None
    b = camd.frame_age_bound("host", 100.0, 4.0, 1000 / 30, 5.0)
    assert b["upper_bound_ms"] == pytest.approx(100.0 + 4.0 + 1000 / 30 + 5.0, abs=0.01)
    assert camd.frame_age_bound("driver", 40.0, 4.0, 1000 / 30)["upper_bound_ms"] == pytest.approx(40.0)
    assert camd.frame_age_bound(None, None, None, None)["upper_bound_ms"] is None
