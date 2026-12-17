"""deploy/nightly.sh (#736): `jobdesk test` over batches of test files (default and slow tiers), then `jobdesk submit --alone` per
timing-marked file in batches, each batch waited for. A throwaway repo and a jobdesk shim stand in for the real ones."""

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
cmd = "sh tools/rtf.sh uv run pytest -q -p no:cacheprovider -m timing"
each = true
"""
TIMING = "sh tools/rtf.sh uv run pytest -q -p no:cacheprovider -m timing"
DEFAULT_WHY = "nightly full run, default and slow tiers (#736)"
FILES = ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]
TIMING_FILES = ["tests/test_a.py", "tests/test_c.py"]


def dry_submit(f: str) -> str:
    return f'jobdesk submit --alone --why "nightly timing lane, alone (#736): {f}" -- {TIMING} {f}'


def logged_submit(f: str) -> str:
    return f"submit --alone --why nightly timing lane, alone (#736): {f} -- {TIMING} {f}"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **GIT_ID})


def checkout_with_tests(tmp: Path) -> Path:
    """A clone (stands for the shared checkout) of an origin whose tests/ has two timing files and one ordinary one."""
    origin, seed, repo = tmp / "origin.git", tmp / "seed", tmp / "repo"
    git(tmp, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp, "init", "-q", "-b", "main", str(seed))
    (seed / "tests").mkdir()
    (seed / ".jobdesk.toml").write_text(TOML)
    # module-level: every test is timing
    (seed / "tests/test_a.py").write_text("import pytest\npytestmark = pytest.mark.timing\n")
    (seed / "tests/test_b.py").write_text("def test_plain():\n    pass\n")
    (seed / "tests/test_c.py").write_text("import pytest\n\n@pytest.mark.timing\ndef test_c():\n    pass\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    git(tmp, "clone", "-q", str(origin), str(repo))
    return repo


def run_nightly(tmp: Path, repo: Path, *args: str, path: str | None = None, chunk: str | None = None):
    env = {
        **os.environ,
        "HOME": str(tmp / "home"),
        "SP2_NIGHTLY_REPO": str(repo),
        "SP2_NIGHTLY_WORK": str(tmp / "work"),
        "PATH": path or os.environ["PATH"],
    }
    env.pop("SP2_NIGHTLY_CHUNK", None)
    if chunk is not None:
        env["SP2_NIGHTLY_CHUNK"] = chunk
    return subprocess.run(
        ["sh", str(ROOT / "deploy/nightly.sh"), *args], env=env, capture_output=True, text=True, timeout=120
    )


def test_dry_run_sends_at_most_chunk_files_per_batch_then_times_each_timing_file_alone(tmp_path):
    repo = checkout_with_tests(tmp_path)
    done = run_nightly(tmp_path, repo, "--dry-run", chunk="2")
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        f'jobdesk test --why "{DEFAULT_WHY}" tests/test_a.py tests/test_b.py',
        f'jobdesk test --why "{DEFAULT_WHY}" tests/test_c.py',
        *[dry_submit(f) for f in TIMING_FILES],
    ]


def test_dry_run_with_the_default_chunk_sends_every_file_in_one_batch(tmp_path):
    repo = checkout_with_tests(tmp_path)
    done = run_nightly(tmp_path, repo, "--dry-run")
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        f'jobdesk test --why "{DEFAULT_WHY}" {" ".join(FILES)}',
        *[dry_submit(f) for f in TIMING_FILES],
    ]


def test_submit_runs_each_batch_from_the_tree_at_origin_main_and_waits_for_each_timing_batch(tmp_path):
    repo = checkout_with_tests(tmp_path)
    shim = tmp_path / "bin"
    shim.mkdir()
    log = tmp_path / "calls"
    # the shim logs each call made from the tree; `submit` answers with a task id, as jobdesk prints it last
    (shim / "jobdesk").write_text(f'#!/bin/sh\necho "$PWD :: $*" >> "{log}"\ncase "$1" in submit) echo 7 ;; esac\n')
    (shim / "jobdesk").chmod(0o755)
    done = run_nightly(tmp_path, repo, "--submit", path=f"{shim}{os.pathsep}{os.environ['PATH']}", chunk="2")
    assert done.returncode == 0, done.stderr
    tree = tmp_path / "work" / "tree"
    assert log.read_text().splitlines() == [
        f"{tree} :: test --why {DEFAULT_WHY} tests/test_a.py tests/test_b.py",
        f"{tree} :: test --why {DEFAULT_WHY} tests/test_c.py",
        *[f"{tree} :: {logged_submit(f)}" for f in TIMING_FILES],
        f"{tree} :: wait 7 7",
    ]


def test_a_chunk_that_is_not_a_positive_integer_is_refused(tmp_path):
    repo = checkout_with_tests(tmp_path)
    done = run_nightly(tmp_path, repo, "--dry-run", chunk="0")
    assert done.returncode == 64
    assert "SP2_NIGHTLY_CHUNK" in done.stderr
