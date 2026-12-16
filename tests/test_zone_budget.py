"""The size budget per zone (tools/complexity_gate.py, #1028), judged against the zone's size at the newest commit WINDOW_DAYS old: host/ in lines, tests/ in
statements (no more than TESTS_PER_HOST x host/'s statement growth in the window, and at least TESTS_FLOOR). The base is read from history (so unused
budget lapses and deleted lines come back), checked here on a scratch repository with dated commits."""

import os
import subprocess
from datetime import UTC, datetime

import pytest

from tools import complexity_gate as cg

SELECTED_BY = ("tools/complexity_gate.py",)
UNIT = "x\n\n"  # one statement on two physical lines: what a formatter's blank lines and wrapped calls make of tests (1.44 lines a statement)


def git(repo, *args, when=None):
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    if when:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = when
    return subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True).stdout


def commit(repo, files, when):
    """`files`: name -> a line count (that many lines of `x`) or the text itself."""
    for name, body in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if isinstance(body, str) else "x\n" * body)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c", when=when)
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q", "-b", "main")
    monkeypatch.setattr(cg, "ROOT", tmp_path)
    monkeypatch.setattr(cg, "ADOPTED", datetime(2000, 1, 1, tzinfo=UTC))
    return tmp_path


def sizes(host_lines=0, host_stmts=0, tests_stmts=0):
    return {"host": cg.Size(host_lines, host_stmts), "tests": cg.Size(tests_stmts * 2, tests_stmts)}


def test_host_over_the_window_budget_is_named_with_the_excess():
    cap = 100 + cg.WINDOW_DAYS * cg.BUDGET_PER_DAY["host"]
    problems = cg.check_zones(sizes(host_lines=cap + 30), sizes(host_lines=100), "abc 2026-12-14")
    assert len(problems) == 1 and "zone host/ is 30 lines over its budget" in problems[0] and "delete" in problems[0]
    assert cg.check_zones(sizes(host_lines=cap), sizes(host_lines=100), "abc 2026-12-14") == []


def test_tests_may_grow_by_the_floor_whatever_host_does_and_not_one_statement_more():
    base = sizes(host_stmts=1000, tests_stmts=5000)
    assert cg.check_zones(sizes(host_stmts=1000, tests_stmts=5000 + cg.TESTS_FLOOR), base, "abc 2026-12-14") == []
    problems = cg.check_zones(sizes(host_stmts=1000, tests_stmts=5000 + cg.TESTS_FLOOR + 7), base, "abc 2026-12-14")
    assert (
        len(problems) == 1
        and "zone tests/ is 7 statements over its allowance" in problems[0]
        and "delete" in problems[0]
    )


def test_tests_that_follow_the_product_get_the_ratio_and_a_shrinking_host_costs_nothing():
    base = sizes(host_stmts=10_000, tests_stmts=20_000)
    grown = cg.TESTS_FLOOR * 3  # far over the floor: only host/'s own growth can pay for it
    assert cg.check_zones(sizes(host_stmts=10_000, tests_stmts=20_000 + grown), base, "abc 2026-12-14") != []
    host_grew = int(grown / cg.TESTS_PER_HOST) + 1
    assert (
        cg.check_zones(sizes(host_stmts=10_000 + host_grew, tests_stmts=20_000 + grown), base, "abc 2026-12-14") == []
    )
    assert (
        cg.tests_allowance(sizes(host_stmts=9_000), sizes(host_stmts=10_000)) == cg.TESTS_FLOOR
    )  # host/ deleted 1,000: the floor, not less


def test_deleting_tests_is_allowance_for_the_next_ones():
    base = sizes(tests_stmts=5000)
    left = cg.budget_left(sizes(tests_stmts=5000 - 400), base)["tests"]
    assert left == cg.TESTS_FLOOR + 400


def test_a_fix_that_adds_nothing_to_host_carries_its_twenty_line_test_where_the_line_budget_had_four_lines_left(repo):
    """The day the budget bound: tests/ had grown by the whole line budget but 4 lines, in a window. A fix with a 20-line test and no host change was
    over the old per-line cap; counted in statements (ten of them) it is a small part of what a window allows."""
    old_budget_lines = cg.WINDOW_DAYS * 1800  # the tests/ line budget it had: 1,800 a day
    commit(repo, {"host/h.py": 10, "tests/t.py": UNIT * 1000}, "2026-12-09T00:00:00+00:00")
    base = git(repo, "rev-parse", "HEAD").strip()
    # the window's growth leaves 4 lines under the old cap; the fix adds ten statements, 20 lines
    (repo / "tests" / "t.py").write_text(UNIT * (1000 + (old_budget_lines - 4) // 2 + 10))
    now, was = cg.zone_sizes(), cg.zone_sizes_at(base)
    assert now["tests"].lines - was["tests"].lines > old_budget_lines  # the old gate: over its cap
    assert cg.check_zones(now, was, "abc 2026-12-09") == []


def test_counts_cover_code_files_of_the_zones_only_and_the_commit_matches_the_tree(repo):
    commit(
        repo,
        {"host/a.py": 3, "host/data.json": 50, "tests/b.mjs": 4, "tests/c.js": 1, "web/x.js": 9, "core/y.py": 7},
        "2026-12-01T00:00:00+00:00",
    )
    assert cg.zone_sizes_at("HEAD") == {"host": cg.Size(3, 3), "tests": cg.Size(5, 5)} == cg.zone_sizes()
    (repo / "host" / "new.py").write_text("y\n" * 2)  # a new file counts in the tree, not at the commit
    assert cg.zone_sizes() == {"host": cg.Size(5, 5), "tests": cg.Size(5, 5)} and cg.zone_sizes_at("HEAD") == {
        "host": cg.Size(3, 3),
        "tests": cg.Size(5, 5),
    }


def test_a_statement_is_what_no_formatter_changes(repo):
    wrapped = "f(\n    1,\n    2,\n    3,\n)\n\n\nclass T:\n    '''doc'''\n\n    def m(self):\n        return 1\n"
    js = "// a comment\n\nconst a = 1;\n/* block\n * more\n */\nlet b;\n"
    commit(
        repo, {"tests/t.py": wrapped, "tests/t.mjs": js, "tests/broken.py": "def (\nx\n\n"}, "2026-12-01T00:00:00+00:00"
    )
    # the Python file: the call, the class, its docstring, `def m`, `return` = 5; the JS file: two code lines; the broken one is no program: its two code lines
    assert cg.zone_sizes_at("HEAD")["tests"] == cg.zone_sizes()["tests"] == cg.Size(12 + 7 + 3, 5 + 2 + 2)


def test_the_base_is_the_newest_commit_a_window_old_and_none_when_the_history_is_younger(repo):
    old = commit(repo, {"host/a.py": 1}, "2026-12-09T00:00:00+00:00")
    mid = commit(repo, {"host/a.py": 9}, "2026-12-11T00:00:00+00:00")
    commit(repo, {"host/a.py": 40}, "2026-12-14T00:00:00+00:00")
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)  # two days back is 12-12 12:00: `mid` is the newest commit before it
    base = cg.window_base(now)
    assert base is not None and base[0] == mid != old
    assert cg.window_base(datetime(2026, 12, 11, 12, tzinfo=UTC)) == (
        old,
        "2026-12-09",
    )  # `old` is a window old by then
    assert cg.window_base(datetime(2026, 12, 10, 12, tzinfo=UTC)) is None  # no commit is two days old yet


def test_the_window_never_reaches_back_before_the_gate_existed(repo, monkeypatch):
    commit(repo, {"host/a.py": 1}, "2026-12-09T00:00:00+00:00")
    after = commit(repo, {"host/a.py": 2}, "2026-12-13T00:00:00+00:00")
    monkeypatch.setattr(cg, "ADOPTED", datetime(2026, 12, 13, 6, tzinfo=UTC))
    base = cg.window_base(datetime(2026, 12, 14, 12, tzinfo=UTC))
    assert base is not None and base[0] == after
