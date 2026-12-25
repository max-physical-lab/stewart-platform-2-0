"""tools/dailyreport.py (#1028): each number is read from its source; a number that cannot be read says "not measured: <why>" (never 0, never
missing); the report is saved every time; and the change column compares with the previous day's file, which may itself hold unmeasured numbers."""

import gzip
import json
import time

import pytest

from tools import dailyops
from tools.dailymeasure import NM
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
    assert str(dr.waits()).startswith(NM + ": ")  # a failed jobdesk is a reason, not a 0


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
    assert isinstance(got, dict)
    assert (got["runs"], got["failed"], got["new_runs"]) == (6, 4, 4)
    assert got["tier1"]["median_s"] == 5.0 and got["tier2"]["median_s"] == 40.0 and got["other"] == 1
    assert (
        got["passed"]["median_s"] == 30.0
        and got["before"]["median_s"] == 50.0
        and got["before_passed"]["median_s"] == 60.0
    )
    monkeypatch.setenv("SP2_JOBDESK_STATE", str(tmp_path / "nowhere"))
    assert dr.lint(now) == dr.nm("no jobdesk ledger at " + str(tmp_path / "nowhere" / "ledger.jsonl"))


def test_lint_with_no_run_in_24_h_is_not_measured_not_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_JOBDESK_STATE", str(tmp_path))
    monkeypatch.setattr(dr, "run", lambda *cmd: "1700000000")
    _ledger(tmp_path, [(1.0, 0, 9.0, "")])  # an old run only
    assert dr.lint(1_000_000.0) == dr.nm("no tools/lint.sh run in the jobdesk ledger in the last 24 h")


def test_the_report_names_what_is_not_measured_and_shows_the_change():
    base = _report(
        **{
            "date": "2026-12-14",
            "waits": {"tasks": 10, "hours": 50.0, "causes": [["short of: cpu", 40.0]]},
            "lint": dr.nm("no lint run"),
            "issues": {
                "window_h": 24,
                "opened": 5,
                "completed": 3,
                "not_planned": 0,
                "duplicate": 0,
                "closed_other": 0,
                "open": 40,
                "open_by_severity": {"high": 0, "mid": 0, "low": 0, "none": 40},
                "high_old": [],
                "high_soon": [],
                "not_planned_closes": [],
                "mode": "OFF",
                "reasons": ["completed 3 >= opened 5, open did not rise"],
                "by_label": {},
            },
            "link_stall": dr.nm("no links/"),
            "suite_cpu": dr.nm("no test task"),
        }
    )
    prev = {
        "date": "2026-12-13",
        "waits": {"hours": 70.0},
        "issues": {"open": 45},
    }
    text = "\n".join(dr.render(base, prev))
    assert text.count(NM + ": ") >= 6
    assert "(-20)" in text and "(-5)" in text and "net (opened - completed) +2" in text
    assert "no earlier file" in "\n".join(dr.render(base, {}))


def test_a_corrupt_or_unmeasured_earlier_file_does_not_stop_the_change_column(tmp_path):
    (tmp_path / "dailyreport").mkdir()
    (tmp_path / "dailyreport" / "2026-12-15.json").write_text('{"date": "2026-12-15", "waits": "not measured: x"}')
    (tmp_path / "dailyreport" / "2026-12-16.json").write_text("{corrupt")
    got = dr.previous(tmp_path, "2026-12-17")
    assert got["date"] == "2026-12-15" and dr.part(got, "waits") == {}


def _link_log(root, events, *, watched=True, name="link-20261217-042055.jsonl"):
    """One REAL hub session's event log under `root`/links, its link time 0 an hour ago (inside the report's 24 h), written now."""
    wall = time.time() - 3600
    head = [
        {"t": 0.0, "kind": "clock", "wall": wall, "mono": 1.0, "scale": 1.0, "segment": 0},
        {"t": 0.05, "kind": "session", "machine": "real:sn:X"},
        *([{"t": 0.1, "kind": "stall_watch", "who": "rust"}] if watched else []),
    ]
    (root / "links").mkdir(exist_ok=True)
    (root / "links" / name).write_text(
        "".join(json.dumps(e) + "\n" for e in [*head, *events, {"t": 1800.0, "kind": "health"}])
    )


def test_metric_8_reads_the_link_reader_and_only_a_watched_quiet_span_is_zero(tmp_path, monkeypatch):
    """Metric 8 is host/analysis/linkstall.py `daily` over the fetched logs (#1850). No links/, no REAL hub session, or sessions without a stall
    watch are "not measured" with the reason, never 0; a watched span with no silence is a measured 0, one with a silence counts it."""
    monkeypatch.setattr(
        dr.linkstall.storage, "offload_root", lambda: None
    )  # this machine's offload disk holds no fixture
    assert str(dr.link_stall(tmp_path)).startswith(NM + ": no links/")  # felix's logs not fetched: named, not zero
    (tmp_path / "links").mkdir()
    assert str(dr.link_stall(tmp_path)) == NM + ": no REAL hub session in the span"
    _link_log(tmp_path, [], watched=False)
    unwatched = dr.link_stall(tmp_path)
    assert str(unwatched).startswith(
        NM + ": link reader silences NOT MEASURED: 1 REAL hub session(s) in the span, none with a stall watch"
    )
    _link_log(tmp_path, [])
    quiet = dr.link_stall(tmp_path)
    assert isinstance(quiet, dict) and quiet["measured"] == 1 and quiet["reader"]["n"] == 0, quiet
    _link_log(tmp_path, [{"t": 600.0, "kind": "thread_stall", "thread": "real-link", "ms": 900.0}])
    stalled = dr.link_stall(tmp_path)
    assert isinstance(stalled, dict) and stalled["reader"]["n"] == 1 and stalled["reader"]["max_ms"] == 900.0, stalled
    text = "\n".join(dr.render(_report(link_stall=stalled), {}))
    assert "link reader (metric 8): link reader (thread) silent >= 250 ms: 1 (" in text
    json.dumps(stalled)  # the day's file holds it as it is


def _report(**over):
    """A day whose every metric is not measured, with `over` replacing some: the render needs each key."""
    base = {
        "date": "2026-12-17",
        "ran_at": "2026-12-17T07:10:00+08:00",
        "span": {"since": "2026-12-16T07:10:00+08:00", "until": "2026-12-17T07:10:00+08:00"},
        "trigger": "auto",
        "waits": dr.nm("x"),
        "lint": dr.nm("x"),
        "issues": dr.nm("x"),
        "link_stall": dr.nm("x"),
        "suite_cpu": dr.nm("x"),
        "mac_only": dr.nm("x"),
        "skips": dr.nm("x"),
        "cost_of_change": dr.nm("x"),
    }
    return base | over


def test_the_report_shows_the_cost_of_change_block_after_the_skips():
    lines = dr.render(_report(), {})
    assert lines.index("C Skips, 24 h: not measured: x") < lines.index("D Cost of change: not measured: x")


def test_a_report_is_saved_with_when_it_ran_the_span_and_its_trigger(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    _no_outside_reads(monkeypatch, tmp_path)
    monkeypatch.setattr(dr.dr, "sweep", lambda repo: [])
    monkeypatch.setattr(dr.dr, "tally", lambda swept, since: ({}, {}, 0))
    assert dr.main(["--save", "--state", str(state), "--trigger", "auto"]) == 0
    day = time.strftime("%Y-%m-%d")
    saved = json.loads((state / "dailyreport" / f"{day}.json").read_text())
    assert saved["trigger"] == "auto" and saved["ran_at"] and saved["span"]["since"] < saved["span"]["until"]


def test_a_crash_is_not_swallowed_as_a_not_measured_line(tmp_path, monkeypatch):
    """Only a missing input is a "not measured" line; a bug in the report itself propagates (non-zero exit under the wrapper)."""
    monkeypatch.setattr(
        dr, "collect", lambda root, trigger="manual", earlier=None: (_ for _ in ()).throw(RuntimeError("bug"))
    )
    with pytest.raises(RuntimeError, match="bug"):
        dr.main(["--save", "--state", str(tmp_path)])


def test_measure_turns_a_failure_or_an_empty_source_into_a_reason_never_a_zero():
    assert dr.measure("why", lambda: 0) == 0  # a real zero is a number
    assert dr.measure("why", lambda: None) == dr.nm("why")
    assert dr.measure("why", lambda: 1 / 0) == dr.nm("why (ZeroDivisionError: division by zero)")

    def gh_died():
        raise SystemExit("debtreport: gh returned nothing")

    assert dr.measure("the GitHub sweep", gh_died) == dr.nm(
        "the GitHub sweep (SystemExit: debtreport: gh returned nothing)"
    )


@pytest.mark.parametrize(
    "xs,q,want", [([1.0, 2.0, 3.0, 4.0, 5.0], 0.9, 5.0), ([7.0], 0.9, 7.0), ([1.0, 2.0], 0.5, 1.0)]
)
def test_nearest_rank_percentile(xs, q, want):
    assert dr.pct(xs, q) == want


def _no_outside_reads(monkeypatch, tmp_path):
    """No jobdesk, GitHub, felix or real ledger in a unit test: each source is the empty or failing one."""
    monkeypatch.setenv("SP2_JOBDESK_STATE", str(tmp_path / "jd"))
    monkeypatch.setattr(dr, "run", lambda *cmd: None)
    monkeypatch.setattr(dailyops, "felix_ci_mac", lambda: None)
    monkeypatch.setattr(dailyops, "suite_cpu", lambda now, rows=None: None)


def test_the_report_is_saved_every_day_with_every_metric_a_number_or_not_measured(tmp_path, monkeypatch):
    """Broken inputs (no jobdesk, no GitHub, no felix copy, no links, no ledger): the report still runs and is saved as
    the day's JSON and text files, and each metric line says "not measured: <why>" (the GitHub failure names its error)."""
    state = tmp_path / "state"
    state.mkdir()
    _no_outside_reads(monkeypatch, tmp_path)

    def gh_gone(repo):
        raise SystemExit("debtreport: gh returned nothing: no token")

    monkeypatch.setattr(dr.dr, "sweep", gh_gone)
    assert dr.main(["--save", "--state", str(state)]) == 0
    day = time.strftime("%Y-%m-%d")  # local day, as the report names its file
    saved = json.loads((state / "dailyreport" / f"{day}.json").read_text())
    text = (state / "dailyreport" / f"{day}.txt").read_text()
    assert text.count(NM + ": ") >= 9
    assert (
        "4 Issues: not measured: the GitHub sweep gave no numbers (SystemExit: debtreport: gh returned nothing: no token)"
        in text
    )
    assert saved["waits"].startswith(NM + ": ") and saved["link_stall"].startswith(NM + ": no links/")
    assert dr.main(["--save", "--state", str(state)]) == 0  # a second run the same day saves over the same two files
    assert sorted(p.name for p in (state / "dailyreport").iterdir()) == [f"{day}.json", f"{day}.txt"]


def test_a_day_with_its_inputs_is_measured_not_marked_as_unmeasured(tmp_path, monkeypatch):
    """The good variant of the broken-input test: with a links dir and a sweep that answers, those numbers are measured."""
    _link_log(tmp_path, [])
    monkeypatch.setattr(dr.linkstall.storage, "offload_root", lambda: None)
    _no_outside_reads(monkeypatch, tmp_path)
    monkeypatch.setattr(dr.dr, "sweep", lambda repo: [])
    monkeypatch.setattr(dr.dr, "tally", lambda swept, since: ({}, {}, 0))
    got = dr.collect(tmp_path)
    assert isinstance(got["issues"], dict)
    assert got["link_stall"]["reader"]["n"] == 0  # a watched quiet half hour: a measured 0
