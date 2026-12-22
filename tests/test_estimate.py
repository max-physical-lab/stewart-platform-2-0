"""The time estimates (estimates/estimate.py, estimates/estimate_history.py): the signature, the fallbacks, the statistics, and that the
history neither double-counts a run nor lets an estimate break the command it describes. No network, no subprocess but git/plat."""

import json
import os
import shlex
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from estimates import estimate as est
from estimates import estimate_key as ek
from estimates import estimate_history as hist

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_ESTIMATE_DIR", str(tmp_path / "estimates"))
    monkeypatch.setenv("SP2_ESTIMATE_NO_PULL", "1")
    monkeypatch.setattr(hist, "machine", lambda: "oscar")
    monkeypatch.setenv(
        "SP2_ESTIMATE_IN_TESTS", "1"
    )  # the unit tests record into their tmp dir (a test's own runs are otherwise skipped)
    yield


def run(cmd, elapsed, machine="oscar", rc=0, started=1000.0, lane=None):
    return {"cmd": cmd, "elapsed_s": float(elapsed), "rc": rc, "machine": machine, "started": started, "lane": lane}


def test_signature_drops_wrappers_worker_counts_and_noise():
    assert (
        est.signature("uv run pytest -q -p no:cacheprovider --no-header -rfE -n auto tests/test_x.py")
        == "pytest tests/test_x.py"
    )
    assert est.signature("nice -n 10 env FOO=1 uv run python -m twin.build") == "python -m twin.build"
    assert est.signature("uv run pytest -q -m '' -n auto --dist worksteal") == "pytest"


def test_signature_makes_repo_paths_relative_and_temp_paths_one_word():
    here = str(ROOT / "tests" / "test_x.py")
    assert est.signature(f"uv run pytest {here}") == "pytest tests/test_x.py"
    assert est.signature("sh -c 'echo x' /private/var/folders/ab/T/tmp.1") == "sh -c echo x <tmp>"


def test_a_checkout_under_tmp_keeps_its_paths_relative(monkeypatch):
    """A Linux node runs a job in /tmp/sp2-run-<sha>-<pid>: its files are repo paths, not temp paths (#757)."""
    monkeypatch.setattr(ek, "ROOT", Path("/tmp/sp2-run-abc-1"))
    assert est.signature("uv run pytest /tmp/sp2-run-abc-1/tests/test_x.py") == "pytest tests/test_x.py"
    assert est.signature("uv run pytest /tmp/elsewhere/test_x.py") == "pytest <tmp>"


def test_family_groups_pytest_files_and_suites_apart():
    assert est.family("pytest tests/a.py tests/b.py") == "pytest:file"
    assert est.family("pytest tests/a.py::test_one") == "pytest:file"
    assert est.family("pytest") == "pytest:suite"
    assert est.family("sh tools/lint.sh --all") == "sh tools/lint.sh"
    assert est.family("python -m twin.build") == "python -m twin.build"


def test_p90_is_nearest_rank():
    assert est.p90(list(range(1, 11))) == 9  # ceil(0.9 * 10) = 9th value
    assert est.p90([5.0]) == 5.0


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
    runs = [
        run("sh tools/lint.sh", s, started=i) for i, s in enumerate([600, 720, 780, 840, 900, 1080, 1200, 1500, 1800])
    ]
    # median of the nine is 900 s (15 min); nearest-rank p90 is the ninth, 1800 s (30 min)
    assert est.line("sh tools/lint.sh", "oscar", runs=runs) == "est. ~15 min (p90 30 min, 9 runs on oscar)"


def test_progress_against_the_estimate():
    runs = [run("sh tools/lint.sh", 600, started=i) for i in range(5)]
    assert "of ~10 min" in est.progress("sh tools/lint.sh", 120, "oscar", runs=runs)
    assert "past the p90" in est.progress("sh tools/lint.sh", 9000, "oscar", runs=runs)


def test_pipeline_total_is_the_sum_of_known_stages():
    runs = [run("npm run build", 100, started=i) for i in range(3)] + [
        run("npm run servo", 50, started=i) for i in range(3)
    ]
    line = est.pipeline_line("assets", ["npm run build", "npm run servo", "npm run delivery"], "oscar", runs=runs)
    assert "~3 min for 3 stages" in line and "1 with no history not counted" in line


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
    (jobs / "status.json").write_text(
        json.dumps({"name": "job-a", "stages": [{"n": 1, "cmd": "x", "started": 5.0, "elapsed_s": 2.0, "rc": 0}]})
    )
    monkeypatch.setattr(hist, "root", lambda: tmp_path)
    assert hist.backfill() == 1
    assert hist.backfill() == 0


def test_load_reads_the_mirror_of_the_other_mac(tmp_path):
    mirror = tmp_path / "estimates" / "mirror" / "felix" / "runs"
    mirror.mkdir(parents=True)
    (mirror / "stage-x-1-1.json").write_text(
        json.dumps({"machine": "felix", "cmd": "sh tools/lint.sh", "elapsed_s": 9, "rc": 0})
    )
    (mirror / "broken.json").write_text("{not json")
    runs = hist.load()
    assert [(r["machine"], r["elapsed_s"]) for r in runs] == [("felix", 9)]


def test_deploy_time_from_the_deploy_log(tmp_path):
    log = tmp_path / "deploy.log"
    rows = [
        {"utc": "2026-12-01T10:00:00Z", "svc": "sim", "sha": "a", "phase": "staged"},
        {"utc": "2026-12-01T10:02:00Z", "svc": "sim", "sha": "a", "phase": "checked"},
        {"utc": "2026-12-01T10:03:00Z", "svc": "sim", "sha": "a", "phase": "live"},
        {"utc": "2026-12-01T11:00:00Z", "svc": "sim", "sha": "b", "phase": "staged"},
        {"utc": "2026-12-01T11:04:00Z", "svc": "sim", "sha": "b", "phase": "live"},
        {
            "utc": "2026-12-01T11:30:00Z",
            "svc": "",
            "sha": "b",
            "phase": "preparing",
        },  # a prepare between two switches is no part of either
        {"utc": "2026-12-01T11:55:00Z", "svc": "", "sha": "c", "phase": "prepared"},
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
    broken = [
        {"cmd": None, "elapsed_s": 5.0, "rc": 0, "machine": "oscar"}
    ]  # a record no reader should have let through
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


def test_every_spelling_of_a_pytest_run_is_one_command():
    same = est.signature("uv run pytest -n 2 tests/a.py")
    assert same == "pytest tests/a.py"
    for spelling in (
        "uv run --frozen python -I -m pytest -n 2 tests/a.py",
        "nice -n5 pytest -n 4 tests/a.py",
        "/usr/bin/pytest --numprocesses 2 tests/a.py",
        "pytest --maxfail=1 --numprocesses=2 tests/a.py",
    ):
        assert est.signature(spelling) == same, spelling


def test_a_redirection_is_not_part_of_the_command():
    """Where the output goes is not what runs: `> log 2>&1` keeps a pytest file in its pool, and is no compound."""
    for base, spellings in (
        (
            "uv run pytest tests/a.py",
            (
                "uv run pytest tests/a.py > log 2>&1",
                "uv run pytest tests/a.py 2>/dev/null",
                "uv run pytest tests/a.py>log",
                "uv run pytest tests/a.py &>> 'my log'",
            ),
        ),
        ("sh tools/lint.sh", ("sh tools/lint.sh 2>&1", "sh tools/lint.sh < /dev/null >&2")),
    ):
        for spelling in spellings:
            assert est.signature(spelling) == est.signature(base), spelling
    assert est.family(est.signature("uv run pytest tests/a.py > log 2>&1")) == "pytest:file"
    assert (
        est.family(est.signature("pytest tests/a.py 2>&1 | tee log")) != "pytest:file"
    )  # (a pipe still is a compound)


def test_a_quoted_angle_bracket_is_data_not_a_redirection():
    """`-k 'a>b'` and `-k 'a>c'` select different tests: their keys differ, keep their quotes' text and stay in the pytest:file pool."""
    a, b = est.signature("uv run pytest -k 'a>b' tests/x.py"), est.signature("uv run pytest -k 'a>c' tests/x.py")
    assert a == "pytest -k a>b tests/x.py" and b == "pytest -k a>c tests/x.py"
    assert est.family(est.signature('uv run pytest -k "not (a>b)" tests/x.py')) == "pytest:file"
    assert est.signature("uv run pytest -n 2 tests/a.py > log") == "pytest tests/a.py"  # (a worker count is no fd)
    assert (
        est.signature("uv run pytest -k '>' tests/x.py") == "pytest -k > tests/x.py"
    )  # (a quoted operator eats no argument)
    assert est.signature("2>/dev/null uv run pytest tests/a.py") == "pytest tests/a.py"  # (a leading redirection)
    assert est.signature('uv run pytest -k "x 2>y" tests/a.py') != est.signature(
        "uv run pytest -k 'x >y' tests/a.py"
    )  # (quoted text kept)


def test_only_an_unquoted_ascii_number_written_against_a_redirection_is_its_fd():
    """bash reads `'2'>x`, `\\2>x` and `²>x` as an argument then a redirection; `-k 2 >2>x` keeps its `2` (the `2` after `>` is a target)."""
    for arg in ("'2'", "\\2", "\u00b2"):
        assert est.signature(f"uv run pytest tests/x.py -k {arg}>x").endswith(
            " -k " + ("²" if arg == "\u00b2" else "2")
        ), arg
    assert est.signature("uv run pytest tests/x.py -k 2 >2>x") == "pytest tests/x.py -k 2"
    assert est.signature("uv run pytest tests/x.py 2>x") == "pytest tests/x.py"  # (the fd itself still goes)


def test_a_backslash_newline_continues_the_line():
    one = est.signature("uv run pytest -q tests/x.py")
    assert (
        est.signature("uv run pytest \\\n  -q tests/x.py") == one == est.signature('uv run pytest "-\\\nq" tests/x.py')
    )


def test_the_repo_pytest_runner_keys_without_its_worker_count():
    sigs = {est.signature(f"sh tools/pytest-run.sh -n {n} tests/a.py") for n in ("2", "4", "auto")}
    assert sigs == {"sh tools/pytest-run.sh tests/a.py"}


def test_a_compound_is_its_own_kind_not_its_first_commands():
    for script in ("pytest tests/a.py && npm run build", "pytest tests/a.py; echo done"):
        for spelling in (script, f"sh -c '{script}'"):
            sig = est.signature(spelling)
            assert est.family(sig) == sig != "pytest:file", spelling  # its length is the chain's, not the pytest file's


def test_a_script_run_with_interpreter_options_is_its_own_kind():
    assert est.family(est.signature("uv run python -I tools/y.py")) == "python -I tools/y.py"
    assert est.family("python -I tools/z.py -n 500") == "python -I tools/z.py -n 500"


def test_a_shell_script_keys_as_the_command_text_it_runs():
    # tools/stages.py records a stage's command text and runs it as `sh -c`: the wrapper is not part of the command
    assert est.signature("sh -c 'a && b'") == est.signature("a && b") == "a && b"


def test_a_felix_job_wrapper_keys_like_the_same_command_run_here():
    words = ["uv", "run", "pytest", "-q", "tests/test_estimate.py"]
    wrapped = "sh -c " + shlex.quote(
        " ".join(f"'{w}'" for w in words)
    )  # tools/felix-run.sh: each word quoted inside the sh -c script
    assert est.signature(wrapped) == est.signature(" ".join(words)) == "pytest tests/test_estimate.py"
    assert est.family(est.signature(wrapped)) == "pytest:file"


def test_a_felix_job_recorded_without_its_inner_quotes_keys_the_same():
    recorded = (
        "sh -c 'npm' 'run' '-s' 'test:changed'"  # the lane's joined argv: the wrapper's quotes are gone, six tokens
    )
    assert (
        est.signature(recorded) == est.signature("npm run -s test:changed") == "npm run test:changed"
    )  # -s is NOISE, as run here
    assert est.family(est.signature(recorded)) == "npm run test:changed"


def test_a_felix_shell_script_job_keys_as_the_script_run_here():
    """#316: a felix job whose argv is `sh -c <script>` is recorded joined, every word quoted, or that record shell-quoted once more.
    Its key is the script's own: the key of the same script run here."""
    script = "npm run lint && uv run pytest -q"
    here = est.signature(f"sh -c '{script}'")
    assert here == "npm run lint && uv run pytest"
    assert est.signature(f"sh -c 'sh' '-c' '{script}'") == here
    assert est.signature("sh -c " + shlex.quote(f"'sh' '-c' '{script}'")) == here


def test_a_felix_job_argv_with_shell_characters_keys_as_its_argv():
    words = [
        "uv",
        "run",
        "python",
        "-I",
        "-c",
        "print(1); import os",
    ]  # `;` and `(` are data in a joined word, never syntax
    joined = "sh -c " + " ".join(f"'{w}'" for w in words)
    assert (
        est.signature(joined)
        == est.signature("uv run python -I -c 'print(1); import os'")
        == "python -I -c print(1); import os"
    )


def test_fmt_rounds_halves_up():
    assert est.fmt(150) == "3 min"  # 2.5 min
    assert est.fmt(89.5) == "90 s"


def test_fmt_rounds_before_it_picks_the_unit():
    assert est.fmt(3575) == "1 h 0 min"  # 59.6 min rounds to 60: an hour, not "60 min"
    assert est.fmt(3569) == "59 min"


def _route(monkeypatch):
    """The checkout sits under home (as on both Macs), and felix has an ssh address."""
    monkeypatch.setattr(hist, "root", lambda: Path.home() / "checkout")
    monkeypatch.setattr(hist.paths, "endpoints", lambda: {"hosts": {"felix": {"ssh": "felix-host"}}})


def _ssh(monkeypatch, answer):
    """Every ssh call gets `answer`; tar and git run for real. Returns the ssh calls made."""
    real_run = subprocess.run
    sent: list[list[str]] = []

    def fake_run(args, **kw):
        if args[0] == "ssh":
            sent.append(list(args))
            return answer
        return real_run(args, **kw)

    monkeypatch.setattr(hist.subprocess, "run", fake_run)
    return sent


def test_a_pull_that_does_not_unpack_is_failed_not_pulled(monkeypatch):
    real_run = subprocess.run

    def fake_run(args, **kw):
        if args[0] == "ssh":  # the peer answers with bytes that are not an archive
            return subprocess.CompletedProcess(args, 0, stdout=b"not a tar", stderr=b"")
        if args[0] == "tar":
            return subprocess.CompletedProcess(args, 2, stdout=b"", stderr=b"tar: not an archive")
        return real_run(args, **kw)  # (git, for the checkout's root)

    _route(monkeypatch)
    monkeypatch.setattr(hist.subprocess, "run", fake_run)
    assert hist.pull() == "failed (unpack)"


def test_a_pull_with_no_ssh_address_is_misconfigured(monkeypatch):
    _route(monkeypatch)
    monkeypatch.setattr(hist.paths, "endpoints", lambda: {"hosts": {}})
    assert hist.pull().startswith("misconfigured")


def test_a_pull_that_cannot_reach_the_peer_says_so_and_backs_off(monkeypatch):
    _route(monkeypatch)
    sent = _ssh(monkeypatch, subprocess.CompletedProcess([], 255, stdout=b"", stderr=b"ssh: connect refused"))
    assert hist.pull() == "unreachable"
    assert hist.pull() == "fresh (last: unreachable)"  # the stamp keeps the verdict: no second attempt within the TTL
    assert len(sent) == 1


def test_a_pull_unpacks_the_peers_runs_into_the_mirror(monkeypatch, tmp_path):
    _route(monkeypatch)
    src = tmp_path / "peer" / "runs"
    src.mkdir(parents=True)
    (src / "stage-x-1-1.json").write_text(
        json.dumps({"machine": "felix", "cmd": "sh tools/lint.sh", "elapsed_s": 9, "rc": 0})
    )
    archive = tmp_path / "peer.tar"
    with tarfile.open(archive, "w") as t:
        t.add(src, arcname="runs")
    _ssh(monkeypatch, subprocess.CompletedProcess([], 0, stdout=archive.read_bytes(), stderr=b""))
    assert hist.pull() == "pulled"
    assert [(r["machine"], r["elapsed_s"]) for r in hist.load()] == [("felix", 9)]


def test_a_peer_with_no_checkout_at_this_path_is_misconfigured(monkeypatch):
    _route(monkeypatch)
    _ssh(monkeypatch, subprocess.CompletedProcess([], 3, stdout=b"", stderr=b""))
    assert hist.pull() == "misconfigured (no checkout at ~/checkout on felix)"


def test_a_pull_in_progress_holds_the_mirror_and_a_dead_claim_gives_way(monkeypatch):
    _route(monkeypatch)
    claim = hist.hist_dir() / "mirror" / "felix" / ".claimed"
    claim.parent.mkdir(parents=True)
    claim.touch()
    sent = _ssh(monkeypatch, subprocess.CompletedProcess([], 255, stdout=b"", stderr=b""))
    assert hist.pull() == "busy" and sent == []  # a live claim: another pull has the mirror
    dead = time.time() - 3600
    os.utime(claim, (dead, dead))  # the claim of a pull that died
    assert hist.pull() == "unreachable" and len(sent) == 1
    assert not claim.exists()  # released when this pull ends


def test_a_stamp_from_the_future_does_not_hold_the_mirror(monkeypatch):
    _route(monkeypatch)
    stamp = hist.hist_dir() / "mirror" / "felix" / ".pulled"
    stamp.parent.mkdir(parents=True)
    stamp.write_text("pulled\n")
    later = time.time() + 3 * 365 * 86400
    os.utime(stamp, (later, later))  # a clock that moved back: this stamp is not fresh
    sent = _ssh(monkeypatch, subprocess.CompletedProcess([], 255, stdout=b"", stderr=b""))
    assert hist.pull() == "unreachable" and len(sent) == 1


def test_a_checkout_outside_home_is_never_pulled_in_the_background(monkeypatch):
    monkeypatch.delenv("SP2_ESTIMATE_NO_PULL")
    monkeypatch.setattr(hist, "root", lambda: Path("/elsewhere/checkout"))
    spawned: list[tuple[object, ...]] = []
    monkeypatch.setattr(hist.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    hist.pull_in_background()
    assert spawned == []  # no spawn that would only say "not-under-home"
    assert hist.pull() == "not-under-home"


def test_an_xdist_run_is_one_record_not_one_per_process(tmp_path):
    """#317: every xdist worker runs the session's finish too (conftest's pytest_sessionfinish): `-n 1` must still write one record."""
    runs = tmp_path / "estimates" / "runs"  # (SP2_ESTIMATE_DIR and SP2_ESTIMATE_IN_TESTS come from _isolated)
    node = "tests/test_estimate.py::test_signature_drops_wrappers_worker_counts_and_noise"
    env = {
        k: v for k, v in os.environ.items() if k != "SP2_STAGED"
    }  # (a stage's run is recorded by the stage: a lane's run must not hide this one)
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-n", "1", "-p", "no:cacheprovider", node],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    recs = [json.loads(f.read_text()) for f in runs.glob("*.json")]
    assert len(recs) == 1, recs


def test_timeout_and_lockf_heads_key_as_the_command_they_run():
    """#321: a job launched as `timeout N …` or `lockf … FILE …` is the same command as run bare: its duration, flags and lock file are not part of it."""
    assert (
        est.signature("timeout 60 uv run pytest tests/a.py")
        == est.signature("pytest tests/a.py")
        == "pytest tests/a.py"
    )
    assert est.signature("timeout -k 5 -s INT 60 pytest tests/a.py") == "pytest tests/a.py"
    assert est.signature("lockf -s -t 0 /tmp/x.lock uv run pytest tests/a.py") == "pytest tests/a.py"
    assert est.signature("lockf -k /tmp/x.lock npm run lint") == est.signature("npm run lint") == "npm run lint"
