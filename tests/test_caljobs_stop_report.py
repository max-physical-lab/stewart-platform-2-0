"""Round 18 #213: a Stop that kills a running fit child reports to the page which job was stopped, at what stage, and what the calibration
file took (rev before -> after); a Stop that finds nothing written says so. A job that ended on its own is no Stop: no report."""

from __future__ import annotations

from pathlib import Path

import pytest

from host.calrun import caljobs


class _Running:
    pid = 4243

    def poll(self):
        return None


REV = {"now": None}  # the calibration file's rev as a Stop finds it (CalStore.rev)


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(caljobs, "LENS", caljobs.LensRecord())
    monkeypatch.setattr(caljobs, "JOBS", caljobs.Jobs())
    monkeypatch.setattr(caljobs, "kill_group", lambda *a, **k: None)
    monkeypatch.setattr(caljobs.CalStore, "rev", lambda self: REV["now"])
    return caljobs


def _job(fresh, tmp_path: Path, rev_before, rev_now, stage="", fraction=0.0):
    job = fresh.Job("cal-13", ["python", "-m", "fit", "lens"], tmp_path / "cal-13.log")
    job.proc, job.state = _Running(), "running"
    job.rev_before, job.stage, job.fraction = rev_before, stage, fraction
    REV["now"] = rev_now
    return job


def test_a_stop_reports_the_job_its_stage_and_what_the_file_took(fresh, tmp_path):
    job = _job(fresh, tmp_path, rev_before=7, rev_now=8, stage="lens fit", fraction=0.42)
    report = job.stop()
    assert (
        report["text"]
        == "calibration job cal-13 (fit lens) stopped at lens fit 42%: the calibration file took rev 7 -> 8"
    )
    assert (report["job"], report["stage"], report["written"], report["rev_before"], report["rev_after"]) == (
        "cal-13",
        "lens fit",
        True,
        7,
        8,
    )
    assert job.stopped is True


def test_a_stop_before_the_first_stage_with_nothing_written_says_so(fresh, tmp_path):
    job = _job(fresh, tmp_path, rev_before=7, rev_now=7)
    report = job.stop()
    assert (
        report["text"]
        == "calibration job cal-13 (fit lens) stopped before its first stage: nothing was written to the calibration file"
    )
    assert (report["stage"], report["written"], report["rev_after"]) == (None, False, 7)


def test_a_job_that_ended_on_its_own_gives_no_report(fresh, tmp_path):
    job = _job(fresh, tmp_path, rev_before=7, rev_now=7)
    job.state = "done"
    assert job.stop() is None and job.stopped is False


def test_cancel_report_names_the_running_job_for_the_page(fresh, tmp_path, monkeypatch):
    job = _job(fresh, tmp_path, rev_before=7, rev_now=7, stage="selfcal", fraction=0.1)
    fresh.JOBS.current = job
    assert (
        fresh.cancel_report()["text"]
        == "calibration job cal-13 (fit lens) stopped at selfcal 10%: nothing was written to the calibration file"
    )
    job.state = "stopped"  # the reader reaps the child and labels it, as on a real kill
    assert fresh.cancel_report() is None, "nothing left running: no report"


def test_two_stops_of_one_job_report_it_once(fresh, tmp_path):
    """Round 19 #223: the reader has not reaped the child yet when the second Stop comes: the job is reported once, the second Stop gets None."""
    job = _job(fresh, tmp_path, rev_before=7, rev_now=8, stage="lens fit", fraction=0.42)
    first, second = job.stop(), job.stop()
    assert first is not None and second is None
