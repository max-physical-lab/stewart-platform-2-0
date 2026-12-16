"""The Stop's job report as the page reads it: host/served/realend.py sends {type: job_stopped} (its fields are the schema's
$defs.job_stopped in host/schema/page.schema.json), and the Calibrate card's line is built from those fields (web/control/calibrate/job.js).
A field the host adds or drops fails here, not as a blank line on the page."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator

from host.calrun import caljobs
from host.served import realend
from tests.livestub import live_stub


class _Running:
    pid = 4243

    def poll(self):
        return None


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "host/schema/page.schema.json").read_text(encoding="utf-8"))


def errors(doc) -> list[str]:
    v = Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/job_stopped"})
    return [e.message for e in v.iter_errors(doc)]


def sent(report, monkeypatch) -> list[dict]:
    """What the session sends for one Stop's cancel report (`report`: what caljobs.cancel_report returns)."""
    monkeypatch.setattr(caljobs, "cancel_report", lambda: report)
    out: list[dict] = []
    owner = SimpleNamespace(_out=out.append)  # the cancel reads no state of the session: only _out
    realend.SessionEnd(cast(Any, owner), lambda: None).cancel_jobs()
    return out


CASES = {
    "written": caljobs.stop_report(
        "cal-13", "lens fit", 0.42, True, 7, 8, "calibration job cal-13 stopped at lens fit 42%: rev 7 -> 8"
    ),
    "before-first-stage": caljobs.stop_report(
        "cal-13", "", 0.0, False, 7, 7, "calibration job cal-13 stopped before its first stage"
    ),
    "lens-record": caljobs.stop_report(
        "lens-a", "recording", None, False, None, None, "lens record a stopped (its frames kept)"
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_the_sent_message_passes_the_schema_definition(case, monkeypatch):
    (msg,) = sent(CASES[case], monkeypatch)
    assert errors(msg) == [], f"{case}: {errors(msg)}"
    assert msg["type"] == "job_stopped"


def test_the_message_carries_exactly_the_schema_fields(monkeypatch):
    (msg,) = sent(CASES["written"], monkeypatch)
    assert set(msg) == set(SCHEMA["$defs"]["job_stopped"]["properties"]), (
        "the host's job_stopped fields and the schema's differ"
    )


def test_a_stop_that_cancels_nothing_sends_no_message(monkeypatch):
    assert sent(None, monkeypatch) == []


def _card_stop(monkeypatch, setup) -> list[dict]:
    """The frames of one card Stop, in the host's order: the calrun job.stop verb answers and sends what it stopped (calhandlers.job_stop ->
    SessionEnd.send_job_stopped); the Stop's cancel (realend.cancel_jobs, stopadmission.run_stop) then finds nothing and sends nothing more.
    `setup` puts a running record or job in place."""
    import time

    from host.calrun import calhandlers

    monkeypatch.setattr(caljobs, "LENS", caljobs.LensRecord())
    monkeypatch.setattr(caljobs, "JOBS", caljobs.Jobs())
    monkeypatch.setattr(caljobs, "camd", lambda path: {})
    monkeypatch.setattr(caljobs, "kill_group", lambda *a, **k: None)
    while (
        caljobs.cancel_report() is not None
    ):  # a report kept by one test is not another's: drained through the public reader
        pass
    setup(time)
    sent: list[dict] = []
    live = live_stub(_out=sent.append)
    live.end = realend.SessionEnd(
        cast(Any, live), lambda: None
    )  # (the session's end: the one sender of job_stopped; it reads the session only for _out)
    calhandlers.job_stop(live, 1, {"type": "calrun", "action": "job.stop", "id": "s1"})
    live.end.cancel_jobs()
    return sent


def test_a_card_stop_of_a_lens_record_sends_its_report_after_the_verb_reply(monkeypatch):
    def running_lens(time):
        caljobs.LENS.name, caljobs.LENS.seconds, caljobs.LENS.t0 = "p10probe", 600, time.monotonic()

    sent = _card_stop(monkeypatch, running_lens)
    assert [m["type"] for m in sent] == ["calrun", "job_stopped"], (
        "the page is told which record was stopped, after the verb's reply"
    )
    report = sent[1]
    assert (report["stage"], report["written"], report["job"]) == ("recording", False, "lens-p10probe")
    assert errors(report) == []


def test_a_card_stop_of_a_running_fit_sends_its_report_once(monkeypatch):
    def running_fit(_time):
        job = caljobs.Job(
            "cal-13", ["python", "-m", "fit", "lens"], Path("none-cal-13.log")
        )  # never started: a fixture's path
        job.proc, job.state, job.stage, job.fraction, job.rev_before = _Running(), "running", "lens fit", 0.4, 7  # type: ignore[assignment]  # a fake process: no reader runs in this test
        caljobs.JOBS.current = job

    sent = _card_stop(monkeypatch, running_fit)
    assert [m["type"] for m in sent] == ["calrun", "job_stopped"], (
        f"one report for one Stop: {[m['type'] for m in sent]}"
    )
    assert sent[1]["job"] == "cal-13" and sent[1]["stage"] == "lens fit"
