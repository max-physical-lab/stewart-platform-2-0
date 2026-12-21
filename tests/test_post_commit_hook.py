"""The post-commit hook names a test weakening at commit time (Test-removed / Test-changed trailers), not minutes later at land (#1303 batch C)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tools/hooks/post-commit", "tools/test_weaken_check.py")
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], env=ENV, check=True, capture_output=True, text=True).stdout


def commit(repo, path, text, msg):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", msg)
    r = subprocess.run(["sh", str(repo / "tools/hooks/post-commit")], cwd=repo, env=ENV, capture_output=True, text=True)
    return r


def make_repo(tmp_path):
    """A repo with the hook, the checker, and a `uv` that runs the checker with this interpreter (uv's own project is not here)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "tools/hooks").mkdir(parents=True)
    shutil.copy(ROOT / "tools/hooks/post-commit", repo / "tools/hooks/post-commit")
    shutil.copy(ROOT / "tools/test_weaken_check.py", repo / "tools/test_weaken_check.py")
    shim = tmp_path / "bin" / "uv"
    shim.parent.mkdir()
    shim.write_text(f'#!/bin/sh\nshift 3\nexec "{sys.executable}" "$@"\n')
    shim.chmod(0o755)
    ENV["PATH"] = f"{shim.parent}{os.pathsep}{ENV['PATH']}"
    return repo


TEST_V1 = "def test_a():\n    assert 1 + 1 == 2\n    assert 2 + 2 == 4\n"


def test_a_commit_that_drops_an_assert_is_named_with_the_trailer_advice_and_the_amend_line(tmp_path):
    repo = make_repo(tmp_path)
    commit(repo, "tests/test_a.py", TEST_V1, "add test_a")
    r = commit(repo, "tests/test_a.py", "def test_a():\n    assert 1 + 1 == 2\n", "drop the second assert")
    assert r.returncode == 0
    assert "weakens a test" in r.stderr and "Test-removed:" in r.stderr
    assert "fix now: git commit --amend" in r.stderr


def test_a_commit_that_keeps_its_assertions_prints_nothing(tmp_path):
    repo = make_repo(tmp_path)
    commit(repo, "tests/test_a.py", TEST_V1, "add test_a")
    r = commit(repo, "tests/test_a.py", TEST_V1 + "\nX = 1\n", "unrelated edit in the test file")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_the_first_commit_has_no_parent_and_prints_nothing(tmp_path):
    repo = make_repo(tmp_path)
    r = commit(repo, "tests/test_a.py", TEST_V1, "the first commit")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
