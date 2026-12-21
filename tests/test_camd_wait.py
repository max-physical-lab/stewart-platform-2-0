"""vision/camd.py: a missing camera is a waiting state (no exit, one line each way), a camera that dies logs its reason as the fatal line the
crash report quotes (#527), and OpenCV's failed-open lines do not reach stderr while camd waits. Fake cameras only."""

from __future__ import annotations

import logging
import os

from host.jsonlog import JsonFormatter
from vision import camd_core as camd
from vision import camopen
from vision.source import CameraError
from vision.target import Target
from tests.test_camd import FakeSrc
from tests.waiting import holds_within


def _events(caplog, name: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "jl_event", None) == name]


def test_a_missing_camera_is_waited_for_and_found_later(caplog):
    caplog.set_level(logging.INFO, logger="vision.camd")
    tries: list[int] = []

    def make() -> camd.Camd:
        tries.append(1)
        if len(tries) < 3:
            raise CameraError("no 1280x960 camera (is it plugged into felix?): 0: camera 0 did not open")
        return camd.Camd(lambda p: FakeSrc(), Target())

    d = camopen.wait_for_camera(make, retry_s=0.001)
    try:
        assert len(tries) == 3 and d.dead is None and d.exit == 0  # waited (no exit), then the camd it made
        assert len(_events(caplog, "camera_wait")) == 1  # one line when the wait began, with the reason
        assert "did not open" in _events(caplog, "camera_wait")[0].getMessage()
        assert len(_events(caplog, "camera_found")) == 1  # one line when it ended
    finally:
        d.gen += (
            1  # a deliberate close, not a camera death: else its grab thread logs "fatal" into the next test (#1023)
        )
        d.src.close()


def test_a_camera_that_dies_logs_its_reason_as_the_fatal_line_the_crash_report_quotes(caplog):
    caplog.set_level(logging.INFO, logger="vision.camd")
    d = camd.Camd(lambda p: FakeSrc([CameraError("unplugged")]), Target())
    assert holds_within(lambda: bool(_events(caplog, "fatal")), 1.0)
    rec = _events(caplog, "fatal")[0]
    assert "unplugged" in rec.getMessage() and d.exit == camd.EXIT_DEAD
    line = JsonFormatter().format(rec)
    assert '"event": "fatal"' in line  # the reporter's grep (hwc/ops/sh/crashreport.sh)


def test_the_failed_open_lines_of_opencv_do_not_reach_stderr_and_the_rest_does(capfd):
    with camopen.stderr_quiet():
        os.write(2, b"OpenCV: camera failed to properly initialize!\n")
    os.write(2, b"after\n")
    assert capfd.readouterr().err == "after\n"
