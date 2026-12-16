"""tools/dailyreport.py (#1028): each of the seven numbers is read from its source, a missing source says "not yet measured", and the report shows the change
from the previous day's file."""

import gzip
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
    assert dr.waits() == {
        "tasks": 8725,
        "hours": 556.3,
        "causes": [["short of: cpu", 188.9], ["not recorded", 138.5], ["behind older tasks", 85.6]],
    }
    monkeypatch.setattr(dr, "run", lambda *cmd: None)
    assert dr.waits() is None


def test_land_reads_asked_landed_wait_and_redone_pushes(monkeypatch):
    out = "last 24 h: 2 asked, 2 landed, 0 not\nwait: median 214 s, p90 300 s, max 400 s\ngate runs 3 for 2 landed; pushes redone 1\n"
    monkeypatch.setattr(dr, "run", lambda *cmd: out)
    got = dr.land()
    assert got == {
        "asked": 2,
        "landed": 2,
        "rejected": 0,
        "wait_median_s": 214,
        "wait_p90_s": 300,
        "gate_runs": 3,
        "redone": 1,
    }
    text = "\n".join(dr.land_block({"land": got}, {"land": {"redone": 4}}))
    assert "pushes redone 1 (-3)" in text and "wait median 214 s" in text
    monkeypatch.setattr(dr, "run", lambda *cmd: None)
    assert dr.land() is None


def _ledger(tmp_path, rows):
    (tmp_path / "output").mkdir()
    lines = []
    for i, (at, rc, run_s, failed) in enumerate(rows):
        token = f"t{i}"
        lines.append(json.dumps({"key": "/r::sh tools/lint.sh", "token": token, "at": at, "rc": rc, "run_s": run_s}))
        if failed:
            with gzip.open(tmp_path / "output" / f"{token}.log.gz", "wt") as f:
                f.write(f"lint: x ok\nlint: failed: {failed} (the later tiers did not run)\n")
    (tmp_path / "ledger.jsonl").write_text("\n".join(lines) + "\n")


def test_lint_tiers_come_from_lint_sh_itself():
    text = "# Tier 0, env\nstep env x\n# Tier 1, cheap\nstep ruff uv run ruff\n  step strict-js y\n# Tier 2, long\nstep rules pytest\nsettle\n"
    assert dr.lint_tiers(text) == {"env": 0, "ruff": 1, "strict-js": 1, "rules": 2}
    assert dr.lint_tiers((dr.ROOT / "tools" / "lint.sh").read_text())["basedpyright"] == 2


def test_lint_splits_failures_by_tier_and_compares_with_before_the_tiered_lint(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_JOBDESK_STATE", str(tmp_path))
    now, cut = 1_000_000.0, 990_000.0
    monkeypatch.setattr(dr, "run", lambda *cmd: str(int(cut)))
    _ledger(
        tmp_path,
        [
            (cut - 100, 1, 50.0, "ratchets"),
            (cut - 50, 0, 60.0, ""),
            (cut + 10, 1, 5.0, "ruff"),
            (cut + 20, 1, 40.0, "rules"),
            (cut + 30, 0, 30.0, ""),
            (cut + 40, 1, 9.0, "nosuchstage"),
        ],
    )
    got = dr.lint(now)
    assert got is not None
    assert (got["runs"], got["failed"], got["new_runs"]) == (6, 4, 4)
    assert got["tier1"]["median_s"] == 5.0 and got["tier2"]["median_s"] == 40.0 and got["other"] == 1
    assert (
        got["passed"]["median_s"] == 30.0
        and got["before"]["median_s"] == 50.0
        and got["before_passed"]["median_s"] == 60.0
    )
    monkeypatch.setenv("SP2_JOBDESK_STATE", str(tmp_path / "nowhere"))
    assert dr.lint(now) is None


def test_real_trials_per_day_count_graded_agent_runs_on_the_real_machine_by_local_day(tmp_path):
    now = time.mktime((2026, 12, 14, 12, 0, 0, 0, 0, -1))
    day = 86400
    real = {"purpose": "grade", "who": "agent", "machine": "real"}
    rows = [
        {**real, "at": now - 3600},
        {**real, "at": now - 7200, "inconclusive": True},
        {**real, "at": now - day},
        {**real, "at": now - 20 * day},  # outside the shown days
        {**real, "at": now - 100, "who": "oracle"},
        {**real, "at": now - 100, "purpose": "calibrate"},
        {"who": "agent", "machine": "real", "at": now - 100},  # an older row: no purpose
        {**real, "at": now - 100, "machine": "emu"},
    ]
    (tmp_path / "agentbench").mkdir()
    (tmp_path / "agentbench" / "index.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    got = dr.real_per_day(tmp_path, now)
    assert got is not None and len(got) == dr.REAL_DAYS
    assert list(got.values())[:2] == [{"trials": 2, "inconclusive": 1}, {"trials": 1, "inconclusive": 0}]
    assert sum(v["trials"] for v in got.values()) == 3
    assert dr.real_per_day(tmp_path / "nowhere", now) is None


def test_agentbench_keeps_the_newest_graded_agent_run_per_task_and_machine(tmp_path):
    rows = [
        {"at": 100, "purpose": "grade", "who": "agent", "task": "tour", "machine": "real", "total": 40.0},
        {
            "at": 200,
            "purpose": "grade",
            "who": "agent",
            "task": "tour",
            "machine": "real",
            "total": 52.0,
            "axes": {"correct": 40, "backfilled": True},
        },
        {"at": 300, "purpose": "calibrate", "who": "agent", "task": "tour", "machine": "real", "total": 99.0},
        {"at": 300, "purpose": "grade", "who": "oracle", "task": "tour", "machine": "real", "total": 100.0},
    ]
    (tmp_path / "agentbench").mkdir()
    (tmp_path / "agentbench" / "index.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    got = dr.bench(tmp_path)
    assert got is not None and got["tour/real"]["total"] == 52.0 and got["tour/real"]["axes"] == {"correct": 40}
    assert dr.bench(tmp_path / "nowhere") is None


@pytest.fixture(autouse=True)
def _no_real_offload(tmp_path, monkeypatch):
    """A test's state dir has no offload twin unless the test makes one (felix's real offload disk is not a fixture)."""
    monkeypatch.setenv("SP2_BACKUP_DEST", str(tmp_path / "no-offload"))


def _card_doc(group, variants, front):
    return json.dumps(
        {
            "card": {group: {"real": {v: {"trials": n} for v, n in variants.items()}, "sim": {}}},
            "checks": {group: {"real": {"front": {"front": front}}}},
        }
    )


def test_card_summarises_the_real_front_per_ball_and_ignores_a_broken_file(tmp_path):
    (tmp_path / "card").mkdir()
    (tmp_path / "card" / "broken.json").write_text("{")
    (tmp_path / "card" / "real.json").write_text(_card_doc("r15mm", {"rest5": 7, "rest8": 9}, ["rest8"]))
    got = dr.card(tmp_path)
    assert got is not None and got["groups"] == {
        "r15mm": {"front": ["rest8"], "trials": {"rest5": 7, "rest8": 9}, "file": "real.json"}
    }
    assert dr.card(tmp_path / "nowhere") is None


def test_a_ball_group_scored_by_two_card_files_is_listed_once_per_file():
    got = dr.card_groups(
        [
            ("b.json", 2.0, _card_doc("pp", {"x": 1}, ["x"])),
            ("a.json", 1.0, _card_doc("pp", {"y": 2}, ["y"])),
            ("c.json", 0.0, _card_doc("q", {"z": 3}, ["z"])),
        ]
    )
    assert sorted(got) == ["pp @ a", "pp @ b", "q"] and got["pp @ b"]["front"] == ["x"]


def test_card_files_retention_moved_are_read_from_the_offload_twin(tmp_path, monkeypatch):
    state, offload = tmp_path / "state", tmp_path / "ssd"
    (state / "card").mkdir(parents=True)
    (offload / "card").mkdir(parents=True)
    (state / "card" / "new.json").write_text(_card_doc("pp", {"x": 1}, ["x"]))
    (offload / "card" / "old.json").write_text(_card_doc("q", {"y": 2}, ["y"]))
    (offload / "card" / "new.json").write_text(
        "{}"
    )  # the same name on both disks: the state dir's file is the one read
    monkeypatch.setenv("SP2_BACKUP_DEST", str(offload))
    got = dr.card(state)
    assert got is not None and sorted(got["groups"]) == ["pp", "q"] and got["groups"]["pp"]["file"] == "new.json"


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
        "bench": {
            "tour/real": {
                "total": 60.0,
                "date": "12-14",
                "axes": {"correct": 48, "calls_pts": 9, "bytes_pts": 8, "failed_pts": 10, "secs": 12.0},
            }
        },
    }
    prev = {
        "date": "2026-12-13",
        "waits": {"hours": 70.0},
        "issues": {"open": 45},
        "bench": {"tour/real": {"total": 50.0, "axes": {"correct": 45}}},
    }
    text = "\n".join(dr.render(base, prev))
    assert text.count("not yet measured") >= 4  # land, lint, size, card (and the per-axis note)
    assert "correct 48 (+3)" in text and "(-20)" in text and "(-5)" in text and "(+10.0)" in text and "net +2" in text
    assert "no earlier file" in "\n".join(dr.render(base, {}))


def test_the_link_reader_line_is_linkstalls_own_and_an_unreadable_log_leaves_the_number_unmeasured(
    tmp_path, monkeypatch, capsys
):
    """Metric 8 has one implementation (host/analysis/linkstall.py): the report passes the state dir and prints `line`, it computes nothing."""
    got = {
        "sessions": 2,
        "hours": 5.0,
        "reader": {"n": 3, "per_hour": 0.6, "max_ms": 8850.0},
        "target": {"n": 1, "max_ms": 300.0},
        "process": {"n": 0, "per_hour": 0.0, "max_ms": 0.0},
        "deploys": [],
        "ticks": None,
    }
    seen = []
    monkeypatch.setattr(dr.linkstall, "daily", lambda root: seen.append(root) or got)
    assert dr.link_stall(tmp_path) == got and seen == [tmp_path]
    base = {
        "date": "2026-12-15",
        "state": "/s",
        "waits": None,
        "land": None,
        "lint": None,
        "issues": {"opened": 0, "closed": 0, "open": 0},
        "size": None,
        "card": None,
        "bench": {},
    }
    text = "\n".join(dr.render(base | {"link_stall": got}, {}))
    assert dr.linkstall.line(got) in text and "longest 8850 ms" in text

    def broken(_root):
        raise OSError("the logs are not there")

    monkeypatch.setattr(dr.linkstall, "daily", broken)
    assert dr.link_stall(tmp_path) is None and "link stall not read" in capsys.readouterr().err
    assert "link reader (metric 8): " + dr.NOT_YET in "\n".join(dr.render(base | {"link_stall": None}, {}))


@pytest.mark.parametrize(
    "xs,q,want", [([1.0, 2.0, 3.0, 4.0, 5.0], 0.9, 5.0), ([7.0], 0.9, 7.0), ([1.0, 2.0], 0.5, 1.0)]
)
def test_nearest_rank_percentile(xs, q, want):
    assert dr.pct(xs, q) == want


def test_the_cards_come_from_the_felix_task_and_none_found_fails_the_report(tmp_path, monkeypatch, capsys):
    """The cards are felix's files: `jobdesk dailycards` (placed there) prints them as one tagged line; with none the report is not saved and exits 1."""
    (tmp_path / "card").mkdir()
    (tmp_path / "card" / "real.json").write_text(_card_doc("r15mm", {"rest8": 9}, ["rest8"]))
    assert dr.main(["--cards-here", "--state", str(tmp_path)]) == 0
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith(dr.CARDS_TAG))
    monkeypatch.setattr(dr, "run", lambda *cmd: f"task 1: noise\n{line}\njobdesk: used 0.1 GB\n")
    got = dr.fetch_cards()
    assert got is not None and got[0][0] == "real.json"
    monkeypatch.setattr(dr, "run", lambda *cmd: None)
    assert dr.fetch_cards() is None
    monkeypatch.setattr(dr, "issues", lambda now: {"opened": 0, "closed": 0, "open": 0})
    empty = tmp_path / "empty"
    assert dr.main(["--cards-here", "--state", str(empty)]) == 1
    assert dr.main(["--save", "--state", str(empty)]) == 1 and not (empty / "dailyreport").exists()
