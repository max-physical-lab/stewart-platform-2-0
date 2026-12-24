"""Metric 4 of the daily report (#1028): the issue flow of stewart-platform-2-0 and the convergence mode it decides, read from the one sweep of the
repo's issues (debtreport.sweep: by number, 50 per GraphQL call, to the first all-null batch). The closing comments of the not-planned closes come
by number too. The org is flagged: issue lists and search are never used."""

import json
import re
from datetime import UTC, datetime, timedelta

from tools import dailyreport as report
from tools import debtreport as dr

SELECTED_BY = ("tools/debtreport.py", "tools/dailyreport.py")

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def ts(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def issue(n, *, created, closed=None, reason=None, state="OPEN", sev=None, title="t"):
    labels = [{"name": f"severity:{sev}"}] if sev else []
    return {
        "number": n,
        "title": title,
        "state": state,
        "stateReason": reason,
        "createdAt": created,
        "closedAt": closed,
        "labels": {"nodes": labels},
        "body": "",
    }


MIXED = [
    issue(1, created=ts(2), title="opened in the window"),
    issue(2, created=ts(5), closed=ts(1), reason="COMPLETED", state="CLOSED", sev="high"),
    issue(3, created=ts(100), closed=ts(3), reason="NOT_PLANNED", state="CLOSED", sev="mid", title="not planned"),
    issue(4, created=ts(200), closed=ts(4), reason="DUPLICATE", state="CLOSED"),
    issue(5, created=ts(80), sev="high", title="old high"),
    issue(6, created=ts(300), closed=ts(250), reason=None, state="CLOSED"),  # closed before the window: counts nowhere
]


def test_the_flow_counts_the_rolling_24_h_and_the_severity_of_the_open_issues():
    comments: dict[int, dict[str, str] | None] = {3: {"body": "closed as not planned: duplicate of #9", "at": ts(3)}}
    f = dr.flow(NOW, MIXED, comments, prev_open=None)
    assert f["opened"] == 2  # #1 and #2 were created in the window
    assert (f["completed"], f["not_planned"], f["duplicate"], f["closed_other"]) == (1, 1, 1, 0)
    assert f["open"] == 2 and f["open_by_severity"] == {"high": 1, "mid": 0, "low": 0, "none": 1}
    assert f["high_old"] == [{"number": 5, "title": "old high", "age_h": 80}]
    assert f["high_soon"] == []  # #5 is already past 72 h; nothing else is aged 48 h to 72 h
    assert f["not_planned_closes"] == [
        {
            "number": 3,
            "title": "not planned",
            "comment": {"body": "closed as not planned: duplicate of #9", "at": ts(3)},
        }
    ]


def test_the_mode_is_on_when_completed_is_below_opened_and_names_the_reason():
    f = dr.flow(NOW, MIXED, {}, prev_open=None)
    assert f["mode"] == "ON" and f["reasons"] == [
        "completed 1 < opened 2",
        "1 severity:high open issue(s) older than 72 h",
    ]


def test_the_mode_is_on_when_the_open_count_rose_since_yesterday():
    closed_more = [
        issue(7, created=ts(300), closed=ts(1), reason="COMPLETED", state="CLOSED"),
        issue(1, created=ts(2)),
    ]
    f = dr.flow(NOW, closed_more, {}, prev_open=0)
    assert f["mode"] == "ON" and f["reasons"] == ["open rose 0 -> 1"]


def test_the_mode_is_on_for_a_high_older_than_72_h_even_when_closes_outnumber_opens():
    only_old_high = [issue(5, created=ts(80), sev="high", title="old high")]
    f = dr.flow(NOW, only_old_high, {}, prev_open=1)
    assert f["mode"] == "ON" and f["reasons"] == ["1 severity:high open issue(s) older than 72 h"]


def test_the_highs_crossing_72_h_within_24_h_are_listed_apart_from_those_already_past_it():
    issues = [
        issue(7, created=ts(60), sev="high", title="crosses in 12 h"),
        issue(8, created=ts(72), sev="high", title="crosses now"),
        issue(9, created=ts(47), sev="high", title="crosses only after 24 h"),
        issue(5, created=ts(80), sev="high", title="already past"),
    ]
    f = dr.flow(NOW, issues, {}, prev_open=None)
    assert [h["number"] for h in f["high_old"]] == [5]
    assert f["high_soon"] == [
        {"number": 8, "title": "crosses now", "age_h": 72, "hours_left": 0},
        {"number": 7, "title": "crosses in 12 h", "age_h": 60, "hours_left": 12},
    ]


def test_metric_4_lists_the_crossing_highs_under_the_past_ones():
    f = dr.flow(NOW, [issue(7, created=ts(60), sev="high", title="due soon")], {}, prev_open=None)
    text = "\n".join(report.render(_day({"issues": f}), {}))
    assert "severity:high open older than 72 h: none" in text
    assert "severity:high crossing 72 h in the next 24 h: 1" in text
    assert "#7  open 2 d 12 h, crosses in 12 h  due soon" in text
    assert text.index("older than 72 h: none") < text.index("crossing 72 h in the next 24 h")


def test_the_mode_is_off_with_the_reason_when_no_rule_fires():
    closed_more = [issue(7, created=ts(300), closed=ts(1), reason="COMPLETED", state="CLOSED")]
    f = dr.flow(NOW, closed_more, {}, prev_open=0)
    assert f["mode"] == "OFF"
    assert f["reasons"] == ["completed 1 >= opened 0, open did not rise, no severity:high open issue older than 72 h"]


def test_without_yesterdays_open_count_the_mode_says_it_is_not_measured_not_off():
    closed_more = [issue(7, created=ts(300), closed=ts(1), reason="COMPLETED", state="CLOSED")]
    f = dr.flow(NOW, closed_more, {}, prev_open=None)
    assert f["mode"].startswith("not measured: ") and f["reasons"] == []


def test_the_closing_comment_is_the_newest_one_posted_up_to_five_minutes_after_the_close(monkeypatch):
    class Done:
        returncode = 0
        stderr = ""
        stdout = json.dumps(
            {
                "data": {
                    "repository": {
                        "n5": {
                            "number": 5,
                            "comments": {
                                "nodes": [
                                    {"body": "earlier discussion", "createdAt": ts(2)},
                                    {"body": "closed as not planned: duplicate of #9", "createdAt": ts(1)},
                                    {"body": "late follow-up", "createdAt": ts(0.5)},
                                ]
                            },
                        },
                        "n6": {},  # a PR number: no Issue fields
                    }
                }
            }
        )

    monkeypatch.setattr(dr.subprocess, "run", lambda *a, **k: Done())
    closes = [{"number": 5, "closedAt": ts(1)}, {"number": 6, "closedAt": ts(1)}]
    got = dr.close_comments("max-physical-lab/stewart-platform-2-0", closes)
    assert got == {5: {"body": "closed as not planned: duplicate of #9", "at": ts(1)}}


def test_the_sweep_reads_50_by_number_with_state_reason_up_to_the_first_all_null_batch(monkeypatch):
    present = {1, 2, 51}
    calls = []

    class Batch:
        returncode = 0
        stderr = ""

        def __init__(self, query):
            numbers = [int(n) for n in re.findall(r"issueOrPullRequest\(number:(\d+)\)", query)]
            repo = {
                f"n{n}": (
                    {
                        "number": n,
                        "state": "OPEN",
                        "stateReason": None,
                        "title": f"t{n}",
                        "createdAt": ts(1),
                        "closedAt": None,
                        "labels": {"nodes": []},
                        "body": "",
                    }
                    if n in present
                    else None
                )
                for n in numbers
            }
            self.stdout = json.dumps({"data": {"repository": repo}})

    def fake_run(cmd, **_kw):
        calls.append(cmd[-1])
        return Batch(cmd[-1])

    monkeypatch.setattr(dr.subprocess, "run", fake_run)
    got = dr.sweep("max-physical-lab/stewart-platform-2-0")
    assert dr.BATCH == 50
    assert [i["number"] for i in got] == [1, 2, 51]
    assert len(calls) == 3  # 1-50, 51-100, then 101-150 is all null: the stop
    assert all("stateReason" in q for q in calls) and "number:50)" in calls[0] and "number:51)" not in calls[0]


def _day(over):
    """A rendered day through the public report: every metric not measured, with `over` replacing some."""
    keys = ("waits", "land", "lint", "size", "card", "bench", "last_graded", "real_trials", "link_stall")
    base = {
        k: report.nm("x")
        for k in (
            *keys,
            "issues",
            "suite_cpu",
            "felix_out_of_pool",
            "mac_only",
            "runner",
            "migrations",
            "skips",
            "cost_of_change",
        )
    }
    base |= {
        "date": "2026-12-17",
        "ran_at": "2026-12-17T07:10:00+08:00",
        "span": {"since": "2026-12-16T07:10:00+08:00", "until": "2026-12-17T07:10:00+08:00"},
        "trigger": "auto",
        "phase0": {"numbers": 0, "of": 8, "automatic": True, "streak": 0, "need": 2},
    }
    return base | over


def test_metric_4_shows_the_flow_and_the_mode_line_and_names_each_issue():
    f = dr.flow(NOW, MIXED, {3: {"body": "closed as not planned: duplicate of #9", "at": ts(3)}}, prev_open=None)
    assert report.convergence_line({"issues": f})[0].startswith("CONVERGENCE ON: completed 1 < opened 2")
    text = "\n".join(report.render(_day({"issues": f}), {}))
    assert "net (opened - completed) +1" in text
    assert "severity:high open older than 72 h: 1" in text
    assert "#5  open 3 d 8 h  old high" in text
    assert "#3  not planned" in text and "| closed as not planned: duplicate of #9" in text


def test_metric_4_reads_yesterdays_open_count_from_the_earlier_day(monkeypatch):
    monkeypatch.setattr(dr, "close_comments", lambda repo, closes: {})
    today = [
        issue(7, created=ts(300), closed=ts(1), reason="COMPLETED", state="CLOSED"),
        issue(1, created=ts(2)),
    ]
    got = report.issues(NOW, today, prev_open=0)
    assert got["mode"] == "ON" and got["reasons"] == ["open rose 0 -> 1"]
    assert report.issues(NOW, today, prev_open=None)["mode"].startswith("not measured: ")
