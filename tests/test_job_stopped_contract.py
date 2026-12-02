"""The Stop's job report as the page reads it: host/served/realend.py sends {type: job_stopped} (its fields are the schema's
$defs.job_stopped in host/schema/page.schema.json), and the Calibrate card's line is built from those fields (web/control/calibrate/job.js).
A field the host adds or drops fails here, not as a blank line on the page."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from types import SimpleNamespace
from jsonschema import Draft202012Validator

from host.calrun import caljobs
from host.served import realend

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
    realend.SessionEnd(owner).cancel_jobs()
    return out


CASES = {
    "written": caljobs.stop_report("cal-13", "lens fit", 0.42, True, 7, 8, "calibration job cal-13 stopped at lens fit 42%: rev 7 -> 8"),
    "before-first-stage": caljobs.stop_report("cal-13", "", 0.0, False, 7, 7, "calibration job cal-13 stopped before its first stage"),
    "lens-record": caljobs.stop_report("lens-a", "recording", None, False, None, None, "lens record a stopped (its frames kept)"),
}


@pytest.mark.parametrize("case", CASES)
def test_the_sent_message_passes_the_schema_definition(case, monkeypatch):
    (msg,) = sent(CASES[case], monkeypatch)
    assert errors(msg) == [], f"{case}: {errors(msg)}"
    assert msg["type"] == "job_stopped"


def test_the_message_carries_exactly_the_schema_fields(monkeypatch):
    (msg,) = sent(CASES["written"], monkeypatch)
    assert set(msg) == set(SCHEMA["$defs"]["job_stopped"]["properties"]), "the host's job_stopped fields and the schema's differ"


def test_a_stop_that_cancels_nothing_sends_no_message(monkeypatch):
    assert sent(None, monkeypatch) == []
