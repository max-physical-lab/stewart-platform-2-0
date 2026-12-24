"""deploy/nightly.sh (#736): `jobdesk test --no-wait` over groups of test files (default and slow tiers), keeping at most
SP2_NIGHTLY_WINDOW of this run's jobs queued or running; then `jobdesk timing --no-wait` for each timing-marked file once the default
lane has drained. Each lane is waited for. A throwaway repo and a jobdesk shim stand in for the real ones."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
TOML = """\
[task.test]
cmd = "sh tools/test-one.sh"
each = true

[task.timing]
cmd = "sh tools/rtf.sh --gate uv run pytest -q -p no:cacheprovider -m timing"
each = true
needs = ["darwin"]
"""
DEFAULT_WHY = "nightly full run, default and slow tiers (#736)"
TIMING_WHY = "nightly timing tier (#736)"
FILES = ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py", "tests/test_d.py"]
TIMING_FILES = ["tests/test_a.py", "tests/test_c.py"]


def dry_test(*files: str) -> str:
    return 'jobdesk test --no-wait --why "{}" {}'.format(DEFAULT_WHY, " ".join(files))


def dry_timing(f: str) -> str:
    return 'jobdesk timing --no-wait --why "{}" {}'.format(TIMING_WHY, f)


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **GIT_ID})


def checkout_with_tests(tmp: Path) -> Path:
    """A clone (stands for the shared checkout) of an origin whose tests/ holds two timing files (module-marked and
    decorator-marked), a plain one, and one that names the marker in a docstring only."""
    origin, seed, repo = tmp / "origin.git", tmp / "seed", tmp / "repo"
    git(tmp, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp, "init", "-q", "-b", "main", str(seed))
    (seed / "tests").mkdir()
    (seed / ".jobdesk.toml").write_text(TOML)
    (seed / "tests/test_a.py").write_text("import pytest\npytestmark = pytest.mark.timing\n")
    (seed / "tests/test_b.py").write_text("def test_plain():\n    pass\n")
    (seed / "tests/test_c.py").write_text("import pytest\n\n@pytest.mark.timing\ndef test_c():\n    pass\n")
    (seed / "tests/test_d.py").write_text(
        '"""Names pytest.mark.timing in a docstring only."""\n\n\ndef test_d():\n    pass\n'
    )
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    git(tmp, "clone", "-q", str(origin), str(repo))
    return repo


def run_nightly(tmp: Path, repo: Path, *args: str, path: str | None = None, window: str | None = None):
    env = {
        **os.environ,
        "HOME": str(tmp / "home"),
        "SP2_NIGHTLY_REPO": str(repo),
        "SP2_NIGHTLY_WORK": str(tmp / "work"),
        "PATH": path or os.environ["PATH"],
    }
    env.pop("SP2_NIGHTLY_WINDOW", None)
    if window is not None:
        env["SP2_NIGHTLY_WINDOW"] = window
    return subprocess.run(
        ["sh", str(ROOT / "deploy/nightly.sh"), *args], env=env, capture_output=True, text=True, timeout=120
    )


def jobs_lines(stdout: str) -> list[str]:
    return [line for line in stdout.splitlines() if line.startswith("jobdesk ")]


def test_dry_run_with_the_default_window_sends_one_group_then_each_timing_file(tmp_path):
    repo = checkout_with_tests(tmp_path)
    done = run_nightly(tmp_path, repo, "--dry-run")
    assert done.returncode == 0, done.stderr
    assert jobs_lines(done.stdout) == [dry_test(*FILES), *[dry_timing(f) for f in TIMING_FILES]]


def test_dry_run_with_a_window_of_three_sends_one_file_per_test_call(tmp_path):
    repo = checkout_with_tests(tmp_path)
    done = run_nightly(tmp_path, repo, "--dry-run", window="3")
    assert done.returncode == 0, done.stderr
    assert jobs_lines(done.stdout) == [*[dry_test(f) for f in FILES], *[dry_timing(f) for f in TIMING_FILES]]


def test_dry_run_selects_node_test_entry_points_and_both_browser_checks(tmp_path):
    repo = checkout_with_tests(tmp_path)
    seed = tmp_path / "seed"
    javascript = [
        "tests/browser/chrome.test.mjs",
        "tests/browser/smoke.mjs",
        "tests/browser/themecheck.mjs",
        "tests/example.test.mjs",
    ]
    for name in [*javascript, "tests/fk_place.mjs", "tests/browser/hostproc.mjs", "tests/browser/shots.mjs"]:
        path = seed / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("// Test discovery fixture.\n")
    git(seed, "add", "tests")
    git(seed, "commit", "-q", "-m", "add JavaScript entry points and helpers")
    git(seed, "push", "-q", "origin", "main")

    done = run_nightly(tmp_path, repo, "--dry-run")
    assert done.returncode == 0, done.stderr
    assert jobs_lines(done.stdout) == [dry_test(*sorted([*FILES, *javascript])), *[dry_timing(f) for f in TIMING_FILES]]


def test_submit_keeps_at_most_the_window_outstanding_and_reports_a_failed_job(tmp_path):
    repo = checkout_with_tests(tmp_path)
    shim = tmp_path / "bin"
    shim.mkdir()
    log, count = tmp_path / "calls", tmp_path / "count"
    # the shim logs each call made from the tree; test and timing print a job id (the count), wait 2 fails
    (shim / "jobdesk").write_text(
        "#!/bin/sh\n"
        f'echo "$PWD :: $*" >> "{log}"\n'
        'case "$1" in\n'
        f'test | timing) n=$(cat "{count}" 2>/dev/null || echo 0); echo $((n + 1)) > "{count}"; echo $((n + 1)) ;;\n'
        '  wait) if [ "$2" = 2 ]; then echo "fake: job 2 failed" >&2; exit 1; fi ;;\n'
        "esac\n"
    )
    (shim / "jobdesk").chmod(0o755)
    done = run_nightly(tmp_path, repo, "--submit", path=f"{shim}{os.pathsep}{os.environ['PATH']}", window="2")
    assert done.returncode == 0, done.stderr
    assert "nightly: job 2 finished with failures" in done.stderr
    tree = tmp_path / "work" / "tree"
    # window 2, one file per call: before the third send the oldest job (1) is waited for; each lane ends by waiting for all of its jobs
    assert log.read_text().splitlines() == [
        f"{tree} :: test --no-wait --why {DEFAULT_WHY} tests/test_a.py",
        f"{tree} :: test --no-wait --why {DEFAULT_WHY} tests/test_b.py",
        f"{tree} :: wait 1",
        f"{tree} :: test --no-wait --why {DEFAULT_WHY} tests/test_c.py",
        f"{tree} :: wait 2",
        f"{tree} :: test --no-wait --why {DEFAULT_WHY} tests/test_d.py",
        f"{tree} :: wait 3",
        f"{tree} :: wait 4",
        f"{tree} :: timing --no-wait --why {TIMING_WHY} tests/test_a.py",
        f"{tree} :: timing --no-wait --why {TIMING_WHY} tests/test_c.py",
        f"{tree} :: wait 5",
        f"{tree} :: wait 6",
    ]


def test_submit_waits_for_every_id_in_a_split_reply_before_timing(tmp_path):
    repo = checkout_with_tests(tmp_path)
    shim = tmp_path / "bin"
    shim.mkdir()
    jobdesk = shim / "jobdesk"
    calls = tmp_path / "calls"
    jobdesk.write_text(
        "#!/bin/sh\n"
        f'echo "$1 $2" >> "{calls}"\n'
        'case "$1" in\n'
        '  test) echo "41 42 43" ;;\n'
        '  timing) case "$5" in tests/test_a.py) echo 44 ;; tests/test_c.py) echo 45 ;; esac ;;\n'
        "esac\n"
    )
    jobdesk.chmod(0o755)
    done = run_nightly(tmp_path, repo, "--submit", path=f"{shim}{os.pathsep}{os.environ['PATH']}")
    assert done.returncode == 0, done.stderr
    assert calls.read_text().splitlines() == [
        "test --no-wait",
        "wait 41",
        "wait 42",
        "wait 43",
        "timing --no-wait",
        "timing --no-wait",
        "wait 44",
        "wait 45",
    ]


def test_a_window_that_is_not_a_positive_integer_is_refused(tmp_path):
    repo = checkout_with_tests(tmp_path)
    done = run_nightly(tmp_path, repo, "--dry-run", window="0")
    assert done.returncode == 64
    assert "SP2_NIGHTLY_WINDOW" in done.stderr
