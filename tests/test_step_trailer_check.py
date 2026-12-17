"""tools/step_trailer_check.py (CLAUDE.md rule 7; #1277): a STEP change needs its source named in the commit; a commit without a STEP change does not."""

import subprocess
from pathlib import Path

import pytest

from tools.step_trailer_check import violations


def _commit(repo: Path, path: str, msg: str) -> None:
    f = repo / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(msg)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg], cwd=repo, check=True)


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _commit(tmp_path, "README.md", "base")
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True, check=True
    ).stdout.strip()
    return tmp_path, base


def _head(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_a_step_change_without_its_source_is_a_violation(repo):
    path, base = repo
    _commit(path, "cad/arm.step", "new export")
    assert violations(base, _head(path), cwd=str(path)) == [_head(path)]


def test_a_step_change_with_its_source_passes(repo):
    path, base = repo
    _commit(path, "cad/arm.step", "re-export\n\nShapr3D-export: arm, 2026-12-17")
    assert violations(base, _head(path), cwd=str(path)) == []


def test_a_commit_without_a_step_change_is_not_judged(repo):
    path, base = repo
    _commit(path, "docs/x.md", "prose")
    assert violations(base, _head(path), cwd=str(path)) == []
