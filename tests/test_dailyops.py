"""tools/dailyops.py: the daily report's numbers read off the scheduler's records: suite CPU-seconds, the short tasks' wait and the cloud dollars before and after
felix leaving the jobdesk executor pool, and the issues' net change per label."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tools import dailyops as ops

NOW = 1_797_300_000.0
KEY = "/p/stewart-platform-2-0::sh tools/test-one.sh tests/test_x.py"


def _row(at, run_s, wait_s=1.0, cores=1.0, key=KEY):
    return {"key": key, "at": at, "run_s": run_s, "wait_s": wait_s, "cores": cores}


def test_suite_cpu_is_cores_times_seconds_of_the_stewart_test_tasks_of_the_last_day():
    rows = [
        _row(NOW - 60, 100.0, cores=0.5),
        _row(NOW - 120, 10.0, cores=2.0),
        _row(NOW - 90000, 500.0),  # older than 24 h
        _row(NOW - 30, 50.0, key="/p/jobdesk::pytest tests/test_a.py"),  # another repo
        _row(NOW - 30, 50.0, key="/p/stewart-platform-2-0::sh tools/lint.sh"),  # not a test task
    ]
    got = ops.suite_cpu(NOW, rows)
    assert got is not None and got["tasks"] == 2 and got["cpu_s"] == 70 and got["max_run_s"] == 100
    assert ops.suite_cpu(NOW, []) is None


def test_short_waits_count_only_tasks_of_three_minutes_or_less_inside_the_span():
    rows = [_row(100.0, 10.0, wait_s=w) for w in (1.0, 2.0, 3.0)] + [
        _row(100.0, ops.SHORT_RUN_S + 1, wait_s=999.0),
        _row(500.0, 5.0, wait_s=77.0),
    ]
    got = ops.short_waits(rows, 0.0, 200.0)
    assert got == {"n": 3, "median_s": 2.0, "p90_s": 3.0}
    assert ops.short_waits(rows, 600.0, 700.0) == {"n": 0, "median_s": None, "p90_s": None}


def test_cloud_dollars_are_the_hourly_price_times_the_part_of_a_node_life_inside_the_span(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_JOBDESK_STATE", str(tmp_path))
    rows = [
        {"usd_h": 0.5, "launched": 1000.0, "ended": 1000.0 + 7200},
        {"usd_h": 1.0, "launched": 1000.0 + 3600},
    ]  # the second is still running
    (tmp_path / "cloud-costs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert ops.cloud_usd(1000.0, 1000.0 + 3600) == 0.5  # the first node's first hour
    assert ops.cloud_usd(1000.0 + 3600, 1000.0 + 7200) == 1.5  # its second hour and the running one's first
    assert ops.cloud_usd(0.0, 500.0) == 0.0


def test_felix_load_reads_the_bench_samples_of_the_span_over_ssh_and_none_when_it_cannot(monkeypatch):
    samples = "".join(
        json.dumps({"t": t, "dt": 5.0, "load": [v, 0, 0], "cpu": []}) + "\n"
        for t, v in ((10.0, 4.0), (20.0, 8.0), (30.0, 100.0))
    )
    seen = []

    class Done:
        stdout = samples + "torn line {\n"

    monkeypatch.setattr(ops.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or Done())
    assert ops.felix_load(5.0, 25.0) == {"n": 2, "median": 6.0, "p90": 8.0, "max": 8.0}
    assert seen[0][-1].startswith(
        "sh -c "
    )  # (felix's login shell is zsh: an unmatched glob would stop the script there)
    monkeypatch.setattr(ops.subprocess, "run", lambda cmd, **kw: (_ for _ in ()).throw(OSError("no ssh")))
    assert ops.felix_load(5.0, 25.0) is None


def test_the_pool_exit_change_splits_the_day_before_from_the_time_since(monkeypatch):
    cut = ops.POOL_EXIT_AT.timestamp()
    monkeypatch.setattr(ops, "felix_load", lambda a, b: {"n": 1, "median": a, "p90": b, "max": b})
    monkeypatch.setattr(ops, "cloud_usd", lambda a, b: round((b - a) / 3600, 3))
    rows = [_row(cut - 10, 5.0, wait_s=30.0), _row(cut + 10, 5.0, wait_s=2.0)]
    got = ops.pool_exit(cut + 3600, rows)
    assert got["before"]["hours"] == 24.0 and got["after"]["hours"] == 1.0
    assert got["before"]["short_wait"]["median_s"] == 30.0 and got["after"]["short_wait"]["median_s"] == 2.0
    assert got["after"]["cloud_usd"] == 1.0
    text = "\n".join(ops.render_felix(got))
    assert "before (24 h)" in text and "after (1 h)" in text and "cloud $1.00" in text
    assert ops.render_felix("not measured: no ledger") == [
        "  felix out of the jobdesk executor pool: not measured: no ledger"
    ]


def test_the_felix_block_says_what_was_kept_on_one_mac_and_what_the_rented_nodes_ran(monkeypatch):
    cut = ops.POOL_EXIT_AT.timestamp()
    monkeypatch.setattr(ops, "felix_load", lambda a, b: None)
    monkeypatch.setattr(ops, "cloud_usd", lambda a, b: 0.0)
    rows = [
        {**_row(cut - 10, 900.0), "where": "felix", "via": "run.sh", "waited": {"bench": 900.0}},
        {**_row(cut + 10, 1800.0), "where": "c1", "via": "run.sh", "waited": {"pinned": 1800.0}},
        {**_row(cut + 20, 600.0), "where": "oscar", "via": None, "waited": {"pinned": 1800.0, "bench": 360.0}},
    ]
    got = ops.pool_exit(cut + 3600, rows)
    assert got["before"]["kept"] == {
        "pinned_h": 0.0,
        "unshippable_h": 0.0,
        "bench_h": 0.25,
        "rented_tasks": 0,
        "rented_run_h": 0.0,
    }
    assert got["after"]["kept"] == {
        "pinned_h": 1.0,
        "unshippable_h": 0.5,
        "bench_h": 0.1,
        "rented_tasks": 1,
        "rented_run_h": 0.5,
    }
    text = "\n".join(ops.render_felix(got))
    assert (
        "kept on one Mac 1 h (not shippable 0.5 h); bench (felix room kept off) 0.1 h; rented nodes 0.5 run-h in 1 task"
        in text
    )
    assert "kept on one Mac 0 h (not shippable 0 h)" in text


def _issue(created, closed=None, labels=("x",)):
    return {
        "createdAt": created.isoformat(),
        "closedAt": closed.isoformat() if closed else None,
        "state": "CLOSED" if closed else "OPEN",
        "labels": {"nodes": [{"name": n} for n in labels]},
    }


@pytest.mark.parametrize("labels", [("severity:high", "audit-3")])
def test_issues_are_netted_per_label_over_the_last_day(labels):
    now = datetime(2026, 12, 15, tzinfo=UTC)
    since = now - timedelta(hours=24)
    issues = [
        _issue(now - timedelta(hours=1), labels=labels),  # opened and still open
        _issue(now - timedelta(hours=30), now - timedelta(hours=2), labels=labels),  # closed in the span
        _issue(now - timedelta(hours=40), labels=("old",)),  # open, but nothing happened in the span
        _issue(now - timedelta(hours=1), labels=()),
    ]
    got = ops.by_label(issues, since)
    assert (
        got["severity:high"] == [1, 1, 1]
        and got["audit-3"] == [1, 1, 1]
        and got["(no label)"] == [1, 0, 1]
        and "old" not in got
    )
    assert "severity:high 1/1/+0 (open 1)" in ops.render_labels(got)[0]
    assert "none opened" in ops.render_labels({})[0]


def _ci(at, rc=0, why="ci-mac", where="felix", token="t1"):
    return {"at": at, "rc": rc, "why": why, "where": where, "token": token, "run_s": 60.0}


def test_the_mac_only_tests_newest_run_of_either_ledger_and_a_missed_night_is_a_finding(monkeypatch):
    """#1852, both pool states: in the pool, the nightly's run on felix is the verdict (passed, or failed: not missing); out of it, the
    submission is refused and no row is written, so a last verdict over MAC_DUE_H old (or none) is missing coverage, put first; felix
    unread with no run on oscar is not measured, never a finding or a pass."""
    cover = _ci(NOW - 50 * 3600, why="ci-mac — Mac coverage at 3071d8a7c", where="oscar", token="o1")
    monkeypatch.setattr(ops, "felix_ci_mac", lambda: [_ci(NOW - 4 * 3600)])
    d = ops.mac_only(NOW, [cover, _row(NOW, 1.0)])
    assert (d["last"]["ledger"], d["age_h"]) == ("felix", 4.0) and ops.mac_finding(d) == []
    assert ops.render_mac(d) == [
        "  Mac-only tests (jobdesk ci-mac, nightly on felix): last judged 4 h ago on felix, passed"
    ]
    monkeypatch.setattr(ops, "felix_ci_mac", lambda: [_ci(NOW - 4 * 3600, rc=1, token="abc")])
    d = ops.mac_only(NOW, [])
    assert ops.mac_finding(d) == [] and "rc 1: tests failed (jobdesk output abc on felix)" in ops.render_mac(d)[0]
    monkeypatch.setattr(ops, "felix_ci_mac", lambda: [])
    d = ops.mac_only(NOW, [cover])
    (finding,) = ops.mac_finding(d)
    assert finding.startswith("!! FINDING: the Mac-only tests (jobdesk ci-mac) have no verdict for 50 h (last ")
    assert "on oscar, rc 0): missing coverage, not a failed test" in finding and "`jobdesk ci-mac`" in finding
    assert "no verdict for over 30 h: missing coverage" in ops.render_mac(d)[0]
    assert "no verdict in either jobdesk ledger" in ops.mac_finding(ops.mac_only(NOW, []))[0]
    monkeypatch.setattr(ops, "felix_ci_mac", lambda: None)
    d = ops.mac_only(NOW, [])
    assert ops.mac_finding(d) == [] and "not measured: felix's jobdesk ledger was not read" in ops.render_mac(d)[0]


def test_felix_ci_mac_reads_the_task_rows_over_ssh_and_none_when_it_cannot(monkeypatch):
    class Done:
        returncode = 0
        stdout = json.dumps(_ci(NOW)) + "\ntorn {\n"

    seen = []
    monkeypatch.setattr(ops.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or Done())
    assert ops.felix_ci_mac() == [_ci(NOW)] and "ledger.jsonl" in seen[0][-1]
    Done.returncode = 1  # grep found no row
    Done.stdout = ""
    assert ops.felix_ci_mac() == []
    Done.returncode = 255  # ssh failed
    assert ops.felix_ci_mac() is None
