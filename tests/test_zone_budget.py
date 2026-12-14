"""The net-line budget per zone (tools/complexity_gate.py, #1028): lines now against the zone's lines WINDOW_DAYS ago plus that many days of budget.
The base is read from history (so unused budget lapses and deleted lines come back), checked here on a scratch repository with dated commits."""

import os
import subprocess
from datetime import UTC, datetime

import pytest

from tools import complexity_gate as cg

SELECTED_BY = ("tools/complexity_gate.py",)


def git(repo, *args, when=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    if when:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = when
    return subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True).stdout


def commit(repo, files, when):
    for name, lines in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n" * lines)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c", when=when)
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q", "-b", "main")
    monkeypatch.setattr(cg, "ROOT", tmp_path)
    monkeypatch.setattr(cg, "ADOPTED", datetime(2000, 1, 1, tzinfo=UTC))
    return tmp_path


def test_over_the_window_budget_is_named_with_the_excess():
    cap = 100 + cg.WINDOW_DAYS * cg.BUDGET_PER_DAY["host"]
    problems = cg.check_zones({"host": cap + 30, "tests": 0}, {"host": 100, "tests": 0}, "abc 2026-12-14")
    assert len(problems) == 1 and "zone host/ is 30 lines over its budget" in problems[0] and "delete" in problems[0]
    assert cg.check_zones({"host": cap, "tests": 0}, {"host": 100, "tests": 0}, "abc 2026-12-14") == []


def test_counts_cover_code_files_of_the_zones_only_and_the_commit_matches_the_tree(repo):
    commit(repo, {"host/a.py": 3, "host/data.json": 50, "tests/b.mjs": 4, "tests/c.js": 1, "web/x.js": 9, "core/y.py": 7}, "2026-12-01T00:00:00+00:00")
    assert cg.zone_lines_at("HEAD") == {"host": 3, "tests": 5} == cg.zone_lines()
    (repo / "host" / "new.py").write_text("y\n" * 2)  # a new file counts in the tree, not at the commit
    assert cg.zone_lines() == {"host": 5, "tests": 5} and cg.zone_lines_at("HEAD") == {"host": 3, "tests": 5}


def test_the_base_is_the_newest_commit_a_window_old_and_none_when_the_history_is_younger(repo):
    old = commit(repo, {"host/a.py": 1}, "2026-12-09T00:00:00+00:00")
    mid = commit(repo, {"host/a.py": 9}, "2026-12-11T00:00:00+00:00")
    commit(repo, {"host/a.py": 40}, "2026-12-14T00:00:00+00:00")
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)  # two days back is 12-12 12:00: `mid` is the newest commit before it
    base = cg.window_base(now)
    assert base is not None and base[0] == mid != old
    assert cg.window_base(datetime(2026, 12, 11, 12, tzinfo=UTC)) == (old, "2026-12-09")  # `old` is a window old by then
    assert cg.window_base(datetime(2026, 12, 10, 12, tzinfo=UTC)) is None  # no commit is two days old yet


def test_the_window_never_reaches_back_before_the_gate_existed(repo, monkeypatch):
    commit(repo, {"host/a.py": 1}, "2026-12-09T00:00:00+00:00")
    after = commit(repo, {"host/a.py": 2}, "2026-12-13T00:00:00+00:00")
    monkeypatch.setattr(cg, "ADOPTED", datetime(2026, 12, 13, 6, tzinfo=UTC))
    base = cg.window_base(datetime(2026, 12, 14, 12, tzinfo=UTC))
    assert base is not None and base[0] == after
