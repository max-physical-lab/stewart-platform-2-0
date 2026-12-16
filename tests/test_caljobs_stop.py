"""calrun.job.stop (host/calrun/caljobs.py stop): one Stop stops what runs. A lens record and a calibration job are never both under way (each
refuses to start while the other runs), and a job whose child has already ended on its own keeps the state it ended in."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from host.calrun import caljobs


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(caljobs, "LENS", caljobs.LensRecord())
    monkeypatch.setattr(caljobs, "JOBS", caljobs.Jobs())
    return caljobs


def test_a_fit_is_refused_while_a_lens_record_runs(fresh, monkeypatch):
    lens = fresh.LENS
    lens.name, lens.seconds, lens.t0, lens.ended = "lens-a", 100, time.monotonic(), ""
    monkeypatch.setattr(
        fresh, "JOBS", type("J", (), {"start": lambda *a, **k: (_ for _ in ()).throw(AssertionError("started"))})()
    )
    with pytest.raises(ValueError, match="lens record lens-a is under way"):
        fresh.fit("lens", "rec1")


def test_a_step_run_is_refused_while_a_lens_record_runs(fresh):
    lens = fresh.LENS
    lens.name, lens.seconds, lens.t0, lens.ended = "lens-a", 100, time.monotonic(), ""
    with pytest.raises(ValueError, match="lens record lens-a is under way"):
        fresh.step_run("validate", "dossier1")


def test_a_lens_record_is_refused_while_a_calibration_job_runs(fresh, monkeypatch, tmp_path: Path):
    job = fresh.Job("cal-7", ["sleep", "5"], tmp_path / "cal-7.log")
    job.state = "running"
    fresh.JOBS.current = job
    monkeypatch.setattr(fresh.boardrec, "camd_post", lambda path: (_ for _ in ()).throw(AssertionError("camd asked")))
    with pytest.raises(ValueError, match="cal-7 is under way"):
        fresh.lens_record({"name": "lens-b", "seconds": 5})


def test_a_stop_after_the_child_ended_on_its_own_keeps_its_state(fresh, monkeypatch, tmp_path: Path):
    job = fresh.Job("cal-9", ["x"], tmp_path / "cal-9.log")

    class Ended:  # the child has exited (its reader has not yet set the state)
        pid = 4242

        def poll(self):
            return 0

    job.proc, job.state = Ended(), "running"
    killed: list = []
    monkeypatch.setattr(fresh, "kill_group", lambda *a, **k: killed.append(a))
    job.stop()
    assert killed == [] and job.stopped is False, "no kill of an ended child, and it is not labelled stopped"
