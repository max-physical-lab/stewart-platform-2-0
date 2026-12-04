"""The time estimates (tools/estimate.py, tools/estimate_history.py): the signature, the fallbacks, the statistics, and that the
history neither double-counts a run nor lets an estimate break the command it describes. No network, no subprocess but git/plat."""

import json
import time
from pathlib import Path

import pytest

from tools import estimate as est
from tools import estimate_history as hist

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_ESTIMATE_DIR", str(tmp_path / "estimates"))
    monkeypatch.setenv("SP2_ESTIMATE_NO_PULL", "1")
    monkeypatch.setattr(hist, "machine", lambda: "oscar")
    monkeypatch.setenv("SP2_ESTIMATE_IN_TESTS", "1")  # the unit tests record into their tmp dir (a test's own runs are otherwise skipped)
    yield


def run(cmd, elapsed, machine="oscar", rc=0, started=1000.0, lane=None):
    return {"cmd": cmd, "elapsed_s": float(elapsed), "rc": rc, "machine": machine, "started": started, "lane": lane}


def test_signature_drops_wrappers_worker_counts_and_noise():
    assert est.signature("uv run pytest -q -p no:cacheprovider --no-header -rfE -n auto tests/test_x.py") == "pytest tests/test_x.py"
    assert est.signature("nice -n 10 env FOO=1 uv run python -m twin.build") == "python -m twin.build"
    assert est.signature("uv run pytest -q -m '' -n auto --dist worksteal") == "pytest"


def test_signature_makes_repo_paths_relative_and_temp_paths_one_word():
    here = str(ROOT / "tests" / "test_x.py")
    assert est.signature(f"uv run pytest {here}") == "pytest tests/test_x.py"
    assert est.signature("sh -c 'echo x' /private/var/folders/ab/T/tmp.1") == "sh -c echo x <tmp>"


def test_family_groups_pytest_files_and_suites_apart():
    assert est.family("pytest tests/a.py tests/b.py") == "pytest:file"
    assert est.family("pytest tests/a.py::test_one") == "pytest:file"
    assert est.family("pytest") == "pytest:suite"
    assert est.family("sh tools/lint.sh --all") == "sh tools/lint.sh"
    assert est.family("python -m twin.build") == "python -m twin.build"


def test_p90_is_nearest_rank():
    assert est._p90(list(range(1, 11))) == 9  # ceil(0.9 * 10) = 9th value
    assert est._p90([5.0]) == 5.0


def test_no_history_is_said_not_guessed():
    assert est.estimate("sh tools/lint.sh", "oscar", runs=[]) is None
    assert "no history" in est.line("sh tools/lint.sh", "oscar", runs=[])


def test_exact_same_machine_beats_other_machine_when_it_has_enough():
    runs = [run("sh tools/lint.sh", 30, "oscar", started=i) for i in range(3)]
    runs += [run("sh tools/lint.sh", 300, "felix", started=i) for i in range(10)]
    e = est.estimate("sh tools/lint.sh", "oscar", runs)
    assert e is not None and e.machine == "oscar" and e.median == 30 and e.basis == "exact"


def test_falls_back_to_the_other_mac_then_says_so():
    runs = [run("sh tools/lint.sh", 300, "felix", started=i) for i in range(4)]
    e = est.estimate("sh tools/lint.sh", "oscar", runs)
    assert e is not None and e.machine == "felix" and e.here == 0
    assert "none on oscar yet" in est.line("sh tools/lint.sh", "oscar", runs=runs)


def test_family_fallback_for_an_unseen_pytest_file_is_marked_as_kind():
    runs = [run(f"pytest tests/test_{i}.py", 10 + i, started=i) for i in range(4)]
    e = est.estimate("pytest tests/test_new.py", "oscar", runs)
    assert e is not None and e.basis == "family" and e.n == 4
    assert "of this kind" in est.line("pytest tests/test_new.py", "oscar", runs=runs)


def test_few_runs_are_rough_and_say_so():
    runs = [run("sh tools/lint.sh", 20, started=1), run("sh tools/lint.sh", 40, started=2)]
    line = est.line("sh tools/lint.sh", "oscar", runs=runs)
    assert line.startswith("est. ~30 s") and "rough" in line and "2 runs on oscar" in line


def test_only_successful_runs_count_and_the_last_thirty_do():
    fails = [run("sh tools/lint.sh", 9999, rc=124, started=i) for i in range(5)]
    old = [run("sh tools/lint.sh", 1000, started=i) for i in range(30)]
    new = [run("sh tools/lint.sh", 10, started=100 + i) for i in range(30)]
    e = est.estimate("sh tools/lint.sh", "oscar", fails + old + new)
    assert e is not None and e.n == 30 and e.median == 10


def test_line_format_matches_the_contract():
    runs = [run("sh tools/lint.sh", s, started=i) for i, s in enumerate([600, 720, 780, 840, 900, 1080, 1200, 1500, 1800])]
    # median of the nine is 900 s (15 min); nearest-rank p90 is the ninth, 1800 s (30 min)
    assert est.line("sh tools/lint.sh", "oscar", runs=runs) == "est. ~15 min (p90 30 min, 9 runs on oscar)"


def test_progress_against_the_estimate():
    runs = [run("sh tools/lint.sh", 600, started=i) for i in range(5)]
    assert "of ~10 min" in est.progress("sh tools/lint.sh", 120, "oscar", runs=runs)
    assert "past the p90" in est.progress("sh tools/lint.sh", 9000, "oscar", runs=runs)


def test_pipeline_total_is_the_sum_of_known_stages():
    runs = [run("npm run build", 100, started=i) for i in range(3)] + [run("npm run servo", 50, started=i) for i in range(3)]
    line = est.pipeline_line("assets", ["npm run build", "npm run servo", "npm run delivery"], "oscar", runs=runs)
    assert "~2 min for 3 stages" in line and "1 with no history not counted" in line


def test_record_stage_is_idempotent_and_skips_unfinished_stages(tmp_path):
    s = {"n": 1, "cmd": "sh tools/lint.sh", "started": 1700000000.5, "elapsed_s": 12.3, "rc": 0}
    hist.record_stage("lint", s, "2 1.5")
    hist.record_stage("lint", s, "2 1.5")  # the same run again (a backfill, a pull)
    hist.record_stage("lint", {"n": 2, "cmd": "x", "started": 1.0}, None)  # no end: not a run
    files = list((tmp_path / "estimates" / "runs").glob("*.json"))
    assert len(files) == 1
    rec = json.loads(files[0].read_text())
    assert rec["elapsed_s"] == 12.3 and rec["lane"] == "2 1.5" and rec["machine"] == "oscar"


def test_backfill_counts_only_new_records(tmp_path, monkeypatch):
    jobs = tmp_path / "design" / "out" / "stages" / "jobs" / "job-a"
    jobs.mkdir(parents=True)
    (jobs / "status.json").write_text(json.dumps({"name": "job-a", "stages": [{"n": 1, "cmd": "x", "started": 5.0, "elapsed_s": 2.0, "rc": 0}]}))
    monkeypatch.setattr(hist, "root", lambda: tmp_path)
    assert hist.backfill() == 1
    assert hist.backfill() == 0


def test_load_reads_the_mirror_of_the_other_mac(tmp_path):
    mirror = tmp_path / "estimates" / "mirror" / "felix" / "runs"
    mirror.mkdir(parents=True)
    (mirror / "stage-x-1-1.json").write_text(json.dumps({"machine": "felix", "cmd": "sh tools/lint.sh", "elapsed_s": 9, "rc": 0}))
    (mirror / "broken.json").write_text("{not json")
    runs = hist.load()
    assert [(r["machine"], r["elapsed_s"]) for r in runs] == [("felix", 9)]


def test_queue_line_uses_the_holder_typical_run(tmp_path):
    jobs = tmp_path / "lane" / "jobs"
    jobs.mkdir(parents=True)
    now = time.time()
    (jobs / "4242").write_text(f"8 {now - 60} {now - 60}\n")  # a holder of 8 slots (4 GB), admitted a minute ago
    runs = [run("uv run pytest tests/x.py", 300, lane="4 2", started=i) for i in range(3)]  # 4 GB: the holder's size, typically 5 min
    runs += [run("npm run space", 600, lane="2 3", started=i) for i in range(3)]  # 2 GB: another size, must not count
    line = est.queue_line(str(tmp_path / "lane"), "oscar", runs=runs)
    assert line.startswith("queue: est. ~4 min until the first holder ends (8 slots"), line


def test_queue_with_no_holder_says_memory_is_the_wait(tmp_path):
    assert "no job holds" in est.queue_line(str(tmp_path / "missing"), "oscar", runs=[])


def test_deploy_time_from_the_deploy_log(tmp_path):
    log = tmp_path / "deploy.log"
    rows = [
        {"utc": "2026-12-01T10:00:00Z", "svc": "sim", "sha": "a", "phase": "staged"},
        {"utc": "2026-12-01T10:02:00Z", "svc": "sim", "sha": "a", "phase": "checked"},
        {"utc": "2026-12-01T10:03:00Z", "svc": "sim", "sha": "a", "phase": "live"},
        {"utc": "2026-12-01T11:00:00Z", "svc": "sim", "sha": "b", "phase": "staged"},
        {"utc": "2026-12-01T11:04:00Z", "svc": "sim", "sha": "b", "phase": "live"},
        {"utc": "2026-12-01T12:00:00Z", "svc": "real", "sha": "c", "phase": "staged"},
        {"utc": "2026-12-01T12:09:00Z", "svc": "real", "sha": "c", "phase": "refused"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    # walls 180 s and 240 s: median 210 s (3.5 min, shown as 4), nearest-rank p90 240 s
    lines = est.deploy_lines("sim", False, log=log)
    assert lines == ["deploy[sim] est. ~4 min (p90 4 min, 2 deploys on oscar)"]
    assert "no history" in est.deploy_lines("real", False, log=log)[0]


def test_timed_records_the_run_and_its_failure(tmp_path, capsys):
    assert est.timed("python -c pass", lambda: 7) == 7
    with pytest.raises(RuntimeError):
        est.timed("python -c fail", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    rcs = sorted(json.loads(p.read_text())["rc"] for p in (tmp_path / "estimates" / "runs").glob("*.json"))
    assert rcs == [0, 1]
    assert "python -c pass:" in capsys.readouterr().err  # the estimate line goes to stderr before the run


def test_a_broken_record_costs_the_line_not_the_command():
    broken = [{"cmd": None, "elapsed_s": 5.0, "rc": 0, "machine": "oscar"}]  # a record no reader should have let through
    out = est.line("sh tools/lint.sh", "oscar", runs=broken)
    assert out.startswith("est. unavailable"), out


def test_backtest_reports_measured_accuracy():
    runs = [run("sh tools/lint.sh", 100 + (i % 3), started=i) for i in range(12)]
    text = est.backtest_report(runs)
    assert text.startswith("backtest: 9 predictions") and "median |error|" in text
    assert "not enough runs" in est.backtest_report([run("x", 1, started=1)])


def test_a_test_s_own_runs_are_not_history(tmp_path, monkeypatch):
    monkeypatch.delenv("SP2_ESTIMATE_IN_TESTS")
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_x.py::test_y (call)")
    hist.record("sh tools/lint.sh", time.time(), 1.0, 0)  # what a stage run inside a test would write
    runs = tmp_path / "estimates" / "runs"
    assert not runs.exists() or not any(runs.glob("*.json"))
