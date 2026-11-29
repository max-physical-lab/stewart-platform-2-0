"""Regression on the master's real skip log (felix ~/tmp/sp2/board/skiplog.jsonl, 2026-11-28/29; copied to tests/fixtures/skip): the rule
(ident/skiprule.py) and the landing trigger (host/skipmonitor.py due) on the numbers the old watcher judged. The log has no crank angles per
still, so `moved` is taken as 0 here: the cases are judged on their errors alone (the rule's `moved` branch is in test_skiprule).

Reading the log, the real facts it pins: the 19-tooth skip on id4 (21.26°, SKIPPED +19), id2 at +3.88° is not a whole tooth (MOVED, never
set right), no logged case had whole teeth on the legs that agree, so none would have been applied by the new rule; and every logged check
passes the θ-based trigger (on, held at 16; off, sagged below 16.5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from host.skipmonitor import due
from ident import skiprule as R

FIX = Path(__file__).parent / "fixtures" / "skip"
ROWS = [json.loads(ln) for ln in (FIX / "skiplog-2026-11-28-29.jsonl").read_text().splitlines()]
JUDGED = [r for r in ROWS if r.get("judged")]


def _j(d: dict) -> R.Judgement:
    return R.Judgement(d["state"], d["theta"], d["e_deg"], d["rms_px"], d["corners"], list(d["bad"]), [0.0] * 6, 0.0)


def test_the_fixture_is_the_real_log():
    assert len(ROWS) == 32 and len(JUDGED) == 15
    assert sum(r["action"] == "no still" for r in ROWS) == 17  # the watcher found no still on 17 checks


@pytest.mark.parametrize("r", JUDGED, ids=lambda r: f"{r['judged']['state']}-{r['judged']['bad']}")
def test_the_logged_bad_legs_are_the_limit_crossings(r):
    e = r["judged"]["e_deg"]
    assert [i for i, x in enumerate(e) if abs(x) >= R.LIMIT] == r["judged"]["bad"]


def test_the_logged_verdicts_are_the_rules():
    checked = 0
    for r in JUDGED:
        e = r["judged"]["e_deg"]
        for name, v in (r.get("verdicts") or {}).items():
            leg = int(name[2:]) - 1
            assert R.verdict(e[leg]) == v, (name, e[leg], v)
            checked += 1
    assert checked >= 15  # the logged MOVED / SKIPPED verdicts all reproduce


def test_the_19_tooth_skip_is_named_and_corrected_whole():
    e = 21.258  # id4, 11-28: the watcher's SKIPPED +19
    assert R.teeth(e) == 19 and R.verdict(e) == "SKIPPED +19 stage-1 tooth"
    assert R.correction(e) == pytest.approx(19 * 1.125)


def test_id2_at_three_point_eight_is_not_a_whole_tooth_and_is_never_set_right():
    e = 3.879
    assert R.teeth(e) == 0 and R.verdict(e).startswith("MOVED")
    assert R.correction(e) == pytest.approx(e)  # the old correction's fallback: the rule never applies it (decide flags it)


def test_no_logged_pair_would_be_applied_by_the_new_rule():
    pairs = [(r["judged"], r["second"]) for r in ROWS if r.get("judged") and r.get("second")]
    assert len(pairs) >= 9
    for first, second in pairs:
        d = R.decide(_j(first), _j(second))
        assert d.action == "flagged", (first["bad"], d)


# Two logged checks were taken under the old trigger (before main 30834c4c, 11-29): released with θ 37–44° on id4, i.e. legs up. The θ-based
# trigger refuses exactly those, and nothing else in the log.
PRE_TRIGGER = [r for r in JUDGED if r["judged"]["state"] == "off" and max(r["judged"]["theta"]) >= 16.0 + 0.5]


def test_the_trigger_refuses_exactly_the_two_pre_trigger_rows():
    assert len(PRE_TRIGGER) == 2
    refused = [r for r in JUDGED if not due(r["judged"]["state"], r["judged"]["theta"], False, None)]
    assert refused == PRE_TRIGGER


def test_a_clean_logged_check_is_ok_and_the_rest_are_due():
    for r in JUDGED:
        j = r["judged"]
        if not j["bad"]:
            assert R.decide(_j(j), _j(j)).action == "ok"
        if r not in PRE_TRIGGER:
            assert due(j["state"], j["theta"], False, None), (j["state"], j["theta"])


def test_the_held_check_at_pose_0_on_11_29_is_within_point_five():
    held = [r["judged"] for r in JUDGED if r["judged"]["state"] == "on" and not r["judged"]["bad"]]
    assert held and all(max(abs(x) for x in j["e_deg"]) < 0.5 for j in held)  # the 11-29 held check: every leg within 0.45–0.5°


def test_the_baseline_file_is_the_real_fit():
    b = json.loads((FIX / "skip-baseline-2026-11-28.json").read_text())
    assert b["stills"] == 38 and round(b["rms_px"], 3) == 0.646
    assert len(b["rod_mm"]) == 6 and len(b["cam"]) == 6 and len(b["board"]) == 4
