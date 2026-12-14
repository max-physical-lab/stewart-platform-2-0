"""tools/dailyreport.py (#1028): each of the seven numbers is read from its source, a missing source says "not yet measured", and the report shows the change
from the previous day's file."""

import json
import time

import pytest

from tools import dailyreport as dr

SELECTED_BY = ("tools/dailyreport.py",)

WAITS = """8725 tasks ended in the last 24 h; they waited 556.3 task-hours
     188.9 h  34%  short of: cpu
     138.5 h  25%  not recorded
      85.6 h  15%  behind older tasks
      72.3 h  13%  set aside: not recorded
by kind of work, the 12 that waited most:
     458.0 h   6970 tasks  median    2m  sh tools/test-one.sh: short of: cpu 35%
"""


def test_waits_reads_the_total_and_the_three_biggest_causes(monkeypatch):
    monkeypatch.setattr(dr, "run", lambda *cmd: WAITS)
    assert dr.waits() == {"tasks": 8725, "hours": 556.3, "causes": [["short of: cpu", 188.9], ["not recorded", 138.5], ["behind older tasks", 85.6]]}
    monkeypatch.setattr(dr, "run", lambda *cmd: None)
    assert dr.waits() is None


def test_land_reads_asked_landed_wait_and_redone_pushes(monkeypatch):
    out = "last 24 h: 2 asked, 2 landed, 0 not\nwait: median 214 s, p90 300 s, max 400 s\ngate runs 3 for 2 landed; pushes redone 1\n"
    monkeypatch.setattr(dr, "run", lambda *cmd: out)
    got = dr.land()
    assert got == {"asked": 2, "landed": 2, "rejected": 0, "wait_median_s": 214, "wait_p90_s": 300, "gate_runs": 3, "redone": 1}
    text = "\n".join(dr.land_block({"land": got}, {"land": {"redone": 4}}))
    assert "pushes redone 1 (-3)" in text and "wait median 214 s" in text
    monkeypatch.setattr(dr, "run", lambda *cmd: None)
    assert dr.land() is None


def test_lint_counts_only_failed_lint_runs_of_the_last_day(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_ESTIMATE_DIR", str(tmp_path))
    (tmp_path / "runs").mkdir()
    (tmp_path / "mirror" / "felix" / "runs").mkdir(parents=True)
    now = time.time()
    rows = [
        ("a", "sh tools/lint.sh", 10, 1, now - 60),
        ("b", "sh tools/lint.sh", 30, 1, now - 120),
        ("c", "sh tools/lint.sh", 90, 0, now - 10),
        ("d", "sh tools/lint.sh", 500, 1, now - 3 * 86400),
        ("e", "pytest", 5, 1, now),
    ]
    for i, (name, cmd, sec, rc, at) in enumerate(rows):
        dest = tmp_path / ("mirror/felix/runs" if i % 2 else "runs")
        (dest / f"{name}.json").write_text(json.dumps({"cmd": cmd, "elapsed_s": sec, "rc": rc, "started": at}))
    assert dr.lint(now) == {"runs": 3, "failed": 2, "median_s": 20.0, "p90_s": 30.0}
    assert dr.lint(now + 10 * 86400) is None  # nothing in the window: not measured


def test_agentbench_keeps_the_newest_graded_agent_run_per_task_and_machine(tmp_path):
    rows = [
        {"at": 100, "purpose": "grade", "who": "agent", "task": "tour", "machine": "real", "total": 40.0},
        {"at": 200, "purpose": "grade", "who": "agent", "task": "tour", "machine": "real", "total": 52.0},
        {"at": 300, "purpose": "calibrate", "who": "agent", "task": "tour", "machine": "real", "total": 99.0},
        {"at": 300, "purpose": "grade", "who": "oracle", "task": "tour", "machine": "real", "total": 100.0},
    ]
    (tmp_path / "agentbench").mkdir()
    (tmp_path / "agentbench" / "index.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    got = dr.bench(tmp_path)
    assert got is not None and got["tour/real"]["total"] == 52.0
    assert dr.bench(tmp_path / "nowhere") is None


def test_card_summarises_the_real_front_per_ball_and_ignores_a_broken_file(tmp_path):
    (tmp_path / "card").mkdir()
    (tmp_path / "card" / "broken.json").write_text("{")
    doc = {
        "card": {"r15mm": {"real": {"rest5": {"trials": 7}, "rest8": {"trials": 9}}, "sim": {}}},
        "checks": {"r15mm": {"real": {"front": {"front": ["rest8"]}}}},
    }
    (tmp_path / "card" / "real.json").write_text(json.dumps(doc))
    got = dr.card(tmp_path)
    assert got is not None and got["groups"] == {"r15mm": {"front": ["rest8"], "trials": {"rest5": 7, "rest8": 9}}}
    assert dr.card(tmp_path / "nowhere") is None


def test_the_report_names_what_is_not_measured_and_shows_the_change():
    base = {
        "date": "2026-12-14",
        "state": "/s",
        "waits": {"tasks": 10, "hours": 50.0, "causes": [["short of: cpu", 40.0]]},
        "land": None,
        "lint": None,
        "issues": {"opened": 5, "closed": 3, "open": 40},
        "size": None,
        "card": None,
        "bench": {"tour/real": {"total": 60.0, "date": "12-14"}},
    }
    prev = {"date": "2026-12-13", "waits": {"hours": 70.0}, "issues": {"open": 45}, "bench": {"tour/real": {"total": 50.0}}}
    text = "\n".join(dr.render(base, prev))
    assert text.count("not yet measured") >= 4  # land, lint, size, card (and the per-axis note)
    assert "(-20)" in text and "(-5)" in text and "(+10.0)" in text and "net +2" in text
    assert "no earlier file" in "\n".join(dr.render(base, {}))


@pytest.mark.parametrize("xs,q,want", [([1.0, 2.0, 3.0, 4.0, 5.0], 0.9, 5.0), ([7.0], 0.9, 7.0), ([1.0, 2.0], 0.5, 1.0)])
def test_nearest_rank_percentile(xs, q, want):
    assert dr.pct(xs, q) == want
