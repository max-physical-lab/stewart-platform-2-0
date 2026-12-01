"""Calibration jobs (host/cal/caljobs.py): one at a time, in their own session, progress from the script's PROGRESS lines; the lens record's
checks happen before camd is asked (no camera here: the refusals are the test's). The fit and step jobs are not started here."""

from __future__ import annotations

import os
import sys
import time

import pytest

from core.proc import group_alive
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


def test_a_non_utf8_byte_in_the_output_does_not_wedge_the_job(tmp_path):
    """The output is decoded with errors='replace': a \\xff byte is one U+FFFD, the job ends done and its slot is free again."""
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\xff\\n'); sys.stdout.flush()"], tmp_path)
    assert wait_for(job, lambda s: s != "running")
    assert job.state == "done" and "\ufffd" in (tmp_path / "cal-1.log").read_text(encoding="utf-8")
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)


class _Boom:
    def match(self, line):
        raise RuntimeError("reader broke")


def test_a_reader_that_dies_ends_the_job_failed_kills_its_child_and_frees_the_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(caljobs, "PROGRESS", _Boom())  # the reader raises on the first line; the child is still sleeping
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "print('x', flush=True); import time; time.sleep(60)"], tmp_path)
    assert wait_for(job, lambda s: s != "running")
    assert job.state.startswith("failed (reader: RuntimeError: reader broke)")
    assert job.proc is not None and job.proc.poll() is not None  # (the child was killed, not left to run)
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)  # (monkeypatch restores PROGRESS at teardown)


def test_stop_kills_the_job_s_session_grandchildren_included(tmp_path):
    jobs = caljobs.Jobs()
    code = ("import subprocess, sys, time\n"
            "g = subprocess.Popen(['sleep', '60'])\n"
            "print('grandchild', g.pid, flush=True)\n"
            "time.sleep(60)\n")
    job = jobs.start([sys.executable, "-c", code], tmp_path)
    assert wait_for(job, lambda s: "grandchild" in (tmp_path / "cal-1.log").read_text())
    grandchild = int((tmp_path / "cal-1.log").read_text().split()[1])
    jobs.stop()
    assert wait_for(job, lambda s: s == "stopped")
    assert job.proc is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(job.proc.pid, 0)  # the group is gone
    assert not group_alive(grandchild)
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)  # a stopped job frees the slot
