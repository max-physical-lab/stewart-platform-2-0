"""Calibration jobs (host/cal/caljobs.py): one at a time, in their own session, progress from the script's PROGRESS lines; the lens record's
checks happen before camd is asked (no camera here: the refusals are the test's). The fit and step jobs are not started here."""

from __future__ import annotations

import sys
import time

import pytest

from host.cal import caljobs


def wait_for(job, state_ok, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if state_ok(job.state):
            return True
        time.sleep(0.02)
    return False


def test_a_job_reports_its_progress_and_ends_done(tmp_path):
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "print('PROGRESS fit 0.5'); print('PROGRESS fit 1.0'); print('ok')"], tmp_path)
    assert wait_for(job, lambda s: s == "done")
    assert job.stage == "fit" and job.fraction == 1.0
    assert "ok" in (tmp_path / "cal-1.log").read_text()


def test_one_job_at_a_time(tmp_path):
    jobs = caljobs.Jobs()
    slow = jobs.start([sys.executable, "-c", "import time; time.sleep(2)"], tmp_path)
    with pytest.raises(ValueError, match="under way"):
        jobs.start([sys.executable, "-c", "print(1)"], tmp_path)
    assert wait_for(slow, lambda s: s == "done", 15.0)
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)  # after it ends, the next one may start


def test_a_failing_job_says_so(tmp_path):
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "import sys; sys.exit(3)"], tmp_path)
    assert wait_for(job, lambda s: s.startswith("failed"))
    assert job.state == "failed (3)"


def test_the_lens_record_refuses_a_bad_name_or_length_before_camd(tmp_path):
    with pytest.raises(ValueError, match="name"):
        caljobs.lens_record({"name": "bad name!"})
    with pytest.raises(ValueError, match="seconds"):
        caljobs.lens_record({"name": "lens-1", "seconds": 0})
