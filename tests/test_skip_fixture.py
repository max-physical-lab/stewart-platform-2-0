"""Regression on the master's real skip log (felix ~/tmp/sp2/board/skiplog.jsonl, 2026-11-28/29; copied to tests/fixtures/skip): the rule
(host/cal/skiprule.py) and the landing trigger (host/cal/skipmonitor.py due) on the numbers the old watcher judged. The log has no crank angles per
still, so `moved` is taken as 0 here: the cases are judged on their errors alone (the rule's `moved` branch is in test_skiprule).

Reading the log, the real facts it pins: the 19-tooth skip on id4 (21.26°, SKIPPED +19), id2 at +3.88° is not a whole tooth (MOVED, never
set right), no logged case had whole teeth on the legs that agree, so none would have been applied by the new rule; and every logged check
passes the θ-based trigger (on, held at 16; off, sagged below 16.5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from host.cal.skipmonitor import due
from host.cal import skiprule as R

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


def test_the_logged_verdicts_are_the_rules_under_the_masters_tolerance(monkeypatch):
    """The verdicts in the log were written by the master's watcher with LIMIT/2 (0.3°) as the tooth tolerance; the derived TOL (0.45°) is
    wider and classifies some of them differently (test_under_the_derived_tolerance...). Here the logged labels are the reference."""
    monkeypatch.setattr(R, "TOL", R.LIMIT / 2)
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


def test_the_tolerance_is_derived_and_pinned():
    """σ_still is the baseline's per-leg crank sd (0.16°, the upper end of 0.11–0.16°); tol = min(3σ, 0.4 tooth) = 0.45° (the cap binds)."""
    assert R.SIGMA_STILL == 0.16 and R.TOL == pytest.approx(0.45)
    assert R.tolerance(0.11) == pytest.approx(0.33) and R.tolerance(0.16) == pytest.approx(0.45)
    assert R.tolerance(0.11) < R.TOL  # the lower end of the measured range would tighten the rule to 0.33°


def test_id4_at_twenty_teeth_is_inside_the_tolerance():
    """The coordinator's question: 22.11° is 0.39° off 20 teeth (22.5°). With σ 0.16° it is inside (0.45°); with σ 0.11° it would be outside."""
    e = 22.11
    assert abs(e - 20 * R.TOOTH[0]) == pytest.approx(0.39, abs=0.01) and abs(e - 20 * R.TOOTH[0]) < R.TOL
    assert R.teeth(e) == 20 and R.verdict(e).startswith("SKIPPED +20")
    assert R.tolerance(0.11) < abs(e - 20 * R.TOOTH[0])  # at σ 0.11° (tol 0.33°) it would not be


def test_under_the_derived_tolerance_four_logged_pairs_would_be_proposed_and_the_six_leg_one_is_global():
    """The 0.4-tooth cap accepts most residuals as some whole number of teeth (80% of the line): the logged pairs that now agree as whole teeth.
    Nothing is written by the monitor itself: the page's write (skipapply) consumes a pending skip (06 P3.7)."""
    pairs = [(r["judged"], r["second"]) for r in ROWS if r.get("judged") and r.get("second")]
    actions = [(a["state"], a["bad"], R.decide(_j(a), _j(b)).action) for a, b in pairs]
    applies = [(s, bad) for s, bad, act in actions if act == "apply"]
    assert len(pairs) == 11
    assert applies == [("off", [4]), ("off", [3]), ("off", [0, 3]), ("stopped", [0, 3])]
    globals_ = [(s, bad) for s, bad, act in actions if act == "global_error"]
    assert globals_ == [("off", [0, 1, 2, 3, 4, 5])]  # the six-leg logged case (2.4–9.0°): a common mode, never a proposal
    flagged = [(s, bad) for s, bad, act in actions if act == "flagged"]
    assert len(flagged) == 6 and ("off", [0, 1, 3, 4, 5]) in flagged  # id2 at +3.88 is never a skip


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
