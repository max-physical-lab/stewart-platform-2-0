"""tools/dailycost.py (#1337): the D block's two numbers for each local day, each from its own raw source. The fixed data pin the day boundaries,
the rules (the test-health replay, the passing runs since the tiered cut), and the reason a block gives when its
source is missing."""

from datetime import UTC, datetime

from tools import dailycost as dc
from tools.dailymeasure import nm, unmeasured

SELECTED_BY = ("tools/dailycost.py",)

NOW = datetime(2026, 12, 18, 9, 0).astimezone()
WEEK = [f"2026-12-{d:02d}" for d in range(12, 19)]


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _at(day: str, hour: int = 0) -> float:
    """A local wall-clock instant: the report's days are local days."""
    return datetime.fromisoformat(f"{day}T{hour:02d}:00").timestamp()


def _issue(number: int, labels: list[str], created: float, closed: float | None = None) -> dict:
    return {
        "number": number,
        "createdAt": _iso(created),
        "closedAt": None if closed is None else _iso(closed),
        "labels": {"nodes": [{"name": name} for name in labels]},
    }


def _run(at: float, rc: int, run_s: float) -> dict:
    return {"at": at, "rc": rc, "run_s": run_s}


def _trend(values: list) -> dict:
    return {"trend": [{"day": d, "value": v} for d, v in zip(WEEK, values, strict=True)]}


def test_the_seven_days_end_today_oldest_first():
    assert dc.local_days(NOW) == WEEK


def test_a_local_day_ends_at_the_next_local_midnight():
    assert dc.day_end("2026-12-17") == _at("2026-12-18")
    assert dc.local_day(dc.day_end("2026-12-17") - 1) == "2026-12-17"


def test_a_test_health_issue_is_red_from_its_creation_until_its_close_and_not_at_the_close_instant():
    t = _at("2026-12-17", 12)
    issues = [
        _issue(1, ["test-health"], _at("2026-12-16")),  # open at t
        _issue(2, ["test-health"], _at("2026-12-16"), closed=t),  # closed at t: not red
        _issue(3, ["test-health"], _at("2026-12-17", 13)),  # created after t
        _issue(4, ["severity:high"], _at("2026-12-16")),  # no test-health label
        _issue(5, ["test-health"], _at("2026-12-16"), closed=_at("2026-12-17", 13)),  # closed after t: red
    ]
    assert dc.red_at(issues, t) == [1, 5]


def test_tests_red_counts_the_issues_open_now_and_replays_each_day():
    issues = [_issue(7, ["test-health"], _at("2026-12-15", 10), closed=_at("2026-12-17", 6))]
    block = dc.collect(NOW, issues, nm("no runs"), nm("no cut"))
    assert block["tests_red"]["numbers"] == []
    assert [t["value"] for t in block["tests_red"]["trend"]] == [0, 0, 0, 1, 1, 0, 0]


def test_the_lint_p50_is_the_median_of_the_days_passing_runs_since_the_cut():
    cut = _at("2026-12-10")
    day = "2026-12-17"
    runs = [
        _run(_at(day, 9), 0, 60.0),
        _run(_at(day, 10), 0, 80.0),
        _run(_at(day, 11), 1, 500.0),  # failed: not in the p50
        _run(_at(day, 12), 0, 100.0),
        _run(_at("2026-12-16", 9), 0, 999.0),  # another day
    ]
    assert dc.lint_p50(runs, day, cut) == 80.0
    assert unmeasured(dc.lint_p50([_run(_at("2026-12-09", 9), 0, 5.0)], "2026-12-09", cut))  # before the cut
    assert unmeasured(dc.lint_p50([], day, cut))


def test_each_block_names_its_own_missing_source_and_the_others_still_read():
    runs = [_run(_at("2026-12-17", 9), 0, 60.0)]
    block = dc.collect(NOW, nm("the GitHub sweep gave no numbers"), runs, _at("2026-12-10"))
    assert block["tests_red"] == "not measured: the GitHub sweep gave no numbers"
    assert [t["value"] for t in block["lint_p50_s"]["trend"]][-2] == 60.0  # 12-17
    no_cut = nm("commit 1a8554623 is not in this checkout's history")
    block = dc.collect(NOW, [], runs, no_cut)
    assert block["lint_p50_s"] == no_cut and block["tests_red"]["numbers"] == []


def test_the_block_prints_each_number_now_its_week_and_each_reason_once():
    no_lint = nm("no passing tools/lint.sh run that day, since the tiered lint (#1031)")
    block = {
        "tests_red": {"numbers": [1202, 1290], **_trend([1, 1, 1, 1, 1, 2, 2])},
        "lint_p50_s": _trend([no_lint, no_lint, 72.0, 73.0, 74.0, 75.0, 76.0]),
    }
    assert dc.line(block) == [
        "D Cost of change (7 days, newest last):",
        "  tests red on main (open test-health issues): 2 (#1202, #1290); 7 d: 1 1 1 1 1 2 2",
        "  lint gate run p50 (passing runs, queue wait excluded): 76 s; 7 d: n/m n/m 72 73 74 75 76",
        f"  {no_lint}",
    ]


def test_a_block_whose_whole_source_is_not_measured_prints_its_reason():
    assert dc.line(nm("the GitHub sweep gave no numbers")) == [
        "D Cost of change: not measured: the GitHub sweep gave no numbers"
    ]
