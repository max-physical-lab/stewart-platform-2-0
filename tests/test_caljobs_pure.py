"""Calibration jobs (host/calrun/caljobs.py): one at a time, in their own session, progress from the script's PROGRESS lines; the lens record's
checks happen before camd is asked (no camera here: the refusals are the test's). The fit and step jobs are not started here."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest

from hwc.ops.proc import group_alive
from host.calrun import caljobs
from tests.waiting import holds_within


def test_a_job_reports_its_progress_and_ends_done(tmp_path):
    jobs = caljobs.Jobs()
    job = jobs.start(
        [sys.executable, "-c", "print('PROGRESS fit 0.5'); print('PROGRESS fit 1.0'); print('ok')"], tmp_path
    )
    assert holds_within(lambda: job.state == "done")
    assert job.stage == "fit" and job.fraction == 1.0
    assert "ok" in (tmp_path / "cal-1.log").read_text()


def test_one_job_at_a_time(tmp_path):
    jobs = caljobs.Jobs()
    slow = jobs.start([sys.executable, "-c", "import time; time.sleep(2)"], tmp_path)
    with pytest.raises(ValueError, match="under way"):
        jobs.start([sys.executable, "-c", "print(1)"], tmp_path)
    assert holds_within(lambda: slow.state == "done", 15.0)
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)  # after it ends, the next one may start


def test_a_failing_job_says_so(tmp_path):
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "import sys; sys.exit(3)"], tmp_path)
    assert holds_within(lambda: job.state.startswith("failed"))
    assert job.state == "failed (3)"


def test_the_lens_record_refuses_a_bad_name_or_length_before_camd(tmp_path):
    with pytest.raises(ValueError, match="name"):
        caljobs.lens_record({"name": "bad name!"})
    with pytest.raises(ValueError, match="seconds"):
        caljobs.lens_record({"name": "lens-1", "seconds": 0})


def test_a_non_utf8_byte_in_the_output_does_not_wedge_the_job(tmp_path):
    """The output is decoded with errors='replace': a \\xff byte is one U+FFFD, the job ends done and its slot is free again."""
    jobs = caljobs.Jobs()
    job = jobs.start(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\xff\\n'); sys.stdout.flush()"], tmp_path
    )
    assert holds_within(lambda: job.state != "running")
    assert job.state == "done" and "\ufffd" in (tmp_path / "cal-1.log").read_text(encoding="utf-8")
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)


class _Boom:
    def match(self, line):
        raise RuntimeError("reader broke")


def test_a_reader_that_dies_ends_the_job_failed_kills_its_child_and_frees_the_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(
        caljobs, "PROGRESS", _Boom()
    )  # the reader raises on the first line; the child is still sleeping
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "print('x', flush=True); import time; time.sleep(60)"], tmp_path)
    assert holds_within(lambda: job.state != "running")
    assert job.state.startswith("failed (reader: RuntimeError: reader broke)")
    assert job.proc is not None and job.proc.poll() is not None  # (the child was killed, not left to run)
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)  # (monkeypatch restores PROGRESS at teardown)


def test_stop_kills_the_job_s_session_grandchildren_included(tmp_path):
    jobs = caljobs.Jobs()
    code = "import subprocess, sys, time\ng = subprocess.Popen(['sleep', '60'])\nprint('grandchild', g.pid, flush=True)\ntime.sleep(60)\n"
    job = jobs.start([sys.executable, "-c", code], tmp_path)
    assert holds_within(lambda: "grandchild" in (tmp_path / "cal-1.log").read_text())
    grandchild = int((tmp_path / "cal-1.log").read_text().split()[1])
    jobs.stop()
    assert holds_within(lambda: job.state == "stopped")
    assert job.proc is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(job.proc.pid, 0)  # the group is gone
    assert not group_alive(grandchild)
    jobs.start([sys.executable, "-c", "print(1)"], tmp_path)  # a stopped job frees the slot


# ---- the long jobs' progress, failure, stop; the lens record's lock, measured progress and refusals (camd is a fake here) ----


def test_a_failed_job_says_what_it_printed_last(tmp_path):
    jobs = caljobs.Jobs()
    job = jobs.start(
        [sys.executable, "-c", "print('loading'); print('singular matrix', flush=True); import sys; sys.exit(2)"],
        tmp_path,
    )
    assert holds_within(lambda: job.state != "running")
    assert job.state == "failed (2): loading | singular matrix"


def test_a_job_that_prints_no_progress_says_so_in_its_view(tmp_path):
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "print(1)"], tmp_path, determinate=False)
    assert job.view()["determinate"] is False
    assert holds_within(lambda: job.state == "done")


def test_stop_ends_a_running_job_as_stopped(tmp_path):
    jobs = caljobs.Jobs()
    job = jobs.start([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path)
    jobs.stop()
    assert holds_within(lambda: job.state != "running", 15.0)
    assert job.state == "stopped"


def _view() -> dict:
    v = caljobs.job_view()
    assert v is not None
    return v


@pytest.fixture
def camd(monkeypatch):
    """A camd that answers: its calls are recorded; `fail` makes it not answer."""
    calls: list[str] = []
    state = {"fail": False}

    def post(path, timeout=5.0):
        calls.append(path)
        if state["fail"]:
            raise OSError("connection refused")
        return {"ok": True, "msg": "recording"}

    monkeypatch.setattr(caljobs.camdctl, "camd_post", post)
    monkeypatch.setattr(caljobs, "LENS", caljobs.LensRecord())
    return SimpleNamespace(calls=calls, state=state)


def test_the_lens_record_refuses_a_missing_or_null_name_before_camd(camd):
    for bad in ({}, {"name": None}, {"name": ""}, {"name": 3}):
        with pytest.raises(ValueError, match="name"):
            caljobs.lens_record(bad)
    assert camd.calls == []


def test_a_camd_that_does_not_answer_is_a_refusal_naming_camd(camd):
    camd.state["fail"] = True
    with pytest.raises(ValueError, match="camd is not answering"):
        caljobs.lens_record({"name": "lens-1", "seconds": 5})
    assert caljobs.LENS.state() == "idle"


def test_one_lens_record_at_a_time_with_measured_progress_and_a_stop_that_asks_camd(camd):
    got = caljobs.lens_record({"name": "lens-1", "seconds": 60})
    assert got["seconds"] == 60 and camd.calls == ["/record?name=lens-1&mode=lens&seconds=60"]
    with pytest.raises(ValueError, match="under way"):
        caljobs.lens_record({"name": "lens-2", "seconds": 5})
    v = _view()
    assert (
        v["state"] == "running"
        and v["stage"] == "recording"
        and 0.0 <= v["fraction"] < 0.5
        and v["determinate"] is True
    )
    stopped, _report = caljobs.stop()
    assert camd.calls[-1] == "/stop" and stopped is not None and stopped["state"] == "stopped"
    assert _view()["state"] == "stopped"


def test_a_lens_record_that_ran_its_length_is_done(camd, monkeypatch):
    caljobs.lens_record({"name": "lens-1", "seconds": 1})
    monkeypatch.setattr(caljobs.LENS, "t0", caljobs.LENS.t0 - 5)  # (its clock ran out: camd records for `seconds`)
    v = _view()
    assert v["state"] == "done" and v["fraction"] == 1.0
