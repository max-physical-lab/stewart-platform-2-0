"""tools/strict_cache.py (#498): a listed path's strict pass is stored under a key over everything its basedpyright check reads, so a path
is checked again exactly when one of those inputs changes. A pass is never stored for content it did not check: a file edited during the
run gives a new key and is not stored; a failing path is never stored; an unreadable closure is never stored."""

from __future__ import annotations

import os
import shutil

import pytest

from source import closure
from tools import strict_cache as sc
from tools import strict_gate as sg

LISTED = ["pkg/a.py", "pkg/c.py"]  # a imports b; c imports nothing; both sit in the pkg package


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A small repo: one module imports its sibling, and every input the key reads exists (their content is arbitrary)."""
    files = {
        "pkg/__init__.py": "",
        "pkg/a.py": "from pkg.b import x\n\ny = x\n",
        "pkg/b.py": "x = 1\n",
        "pkg/c.py": "z = 2\n",
        "pyproject.toml": "[tool.basedpyright]\n",
        "uv.lock": "lock\n",
        ".python-version": "3.13\n",
        "tools/strict_gate.py": "# gate\n",
        "tools/strict_cache.py": "# cache\n",
        "source/closure.py": "# closure\n",
        "typings/x.pyi": "x: int\n",
        ".basedpyright/baseline.json": "{}\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    monkeypatch.setattr(sc, "ROOT", tmp_path)
    monkeypatch.setattr(sc, "CACHE", tmp_path / "passes")
    monkeypatch.setattr(closure, "ROOT", tmp_path)
    monkeypatch.setattr(sc.metadata, "version", lambda name: "1.0.0")  # the checker's version: a fixed one here
    return tmp_path


def _check(paths: list[str]) -> list[str]:
    """One run that passes every stale path, as check_listed does it: the paths it checked."""
    keys = sc.keys(paths)
    todo = sc.stale(keys)
    sc.store(keys, todo)
    return todo


def test_a_pass_is_kept_until_something_it_reads_changes(repo):
    assert _check(LISTED) == LISTED  # first run: nothing stored yet
    assert _check(LISTED) == []  # both kept
    (repo / "pkg/b.py").write_text("x = 2\n")  # imported by a
    assert _check(LISTED) == ["pkg/a.py"]  # c's closure is unchanged
    assert _check(LISTED) == []


def test_an_unrelated_edit_checks_nothing_else(repo):
    _check(LISTED)
    (repo / "pkg/c.py").write_text("z = 3\n")
    assert _check(LISTED) == ["pkg/c.py"]


def test_the_import_graph_is_read_fresh(repo):
    """An import added to a file changes its closure: source/closure.py memoizes the graph per process, the keys must not."""
    _check(LISTED)
    (repo / "pkg/a.py").write_text("from pkg.c import z\n\ny = z\n")
    assert _check(LISTED) == ["pkg/a.py"]


def test_a_listed_directory_is_keyed_by_every_file_under_it(repo):
    """The strict list has a directory entry (host/safety): basedpyright checks every .py under it, so each of them is in its key."""
    (repo / "pkg/sub").mkdir()
    (repo / "pkg/sub/m.py").write_text("m = 1\n")
    (repo / "pkg/sub/deep").mkdir()
    (repo / "pkg/sub/deep/n.py").write_text("n = 1\n")
    dirs = ["pkg/sub", "pkg/c.py"]
    _check(dirs)
    assert _check(dirs) == []
    (repo / "pkg/sub/deep/n.py").write_text("n = 2\n")
    assert _check(dirs) == ["pkg/sub"]


def test_a_package_init_on_the_way_is_part_of_the_key(repo):
    _check(LISTED)
    (repo / "pkg/__init__.py").write_text("# re-export\n")
    assert _check(LISTED) == LISTED  # both files sit under that package


@pytest.mark.parametrize(
    "rel",
    [
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "typings/x.pyi",
        ".basedpyright/baseline.json",
        "tools/strict_gate.py",
        "tools/strict_cache.py",
        "source/closure.py",
    ],
)
def test_an_input_outside_the_closure_checks_every_path(repo, rel):
    _check(LISTED)
    (repo / rel).write_text((repo / rel).read_text() + "# changed\n")
    assert _check(LISTED) == LISTED


def test_the_checker_version_checks_every_path(repo, monkeypatch):
    _check(LISTED)
    monkeypatch.setattr(sc.metadata, "version", lambda name: "1.0.1")
    assert _check(LISTED) == LISTED


def test_a_file_edited_during_the_run_is_not_stored(repo):
    """The key was taken from x = 1; the file is x = 3 when the check ends. Restored to x = 1, a's pass must not be found."""
    keys = sc.keys(LISTED)
    (repo / "pkg/b.py").write_text("x = 3\n")
    sc.store(keys, LISTED)
    (repo / "pkg/b.py").write_text("x = 1\n")
    assert sc.stale(sc.keys(LISTED)) == ["pkg/a.py"]


def test_a_path_whose_closure_cannot_be_read_is_never_stored(repo):
    (repo / "pkg/c.py").write_text("def broken(:\n")
    keys = sc.keys(LISTED)
    assert keys["pkg/c.py"] is None
    sc.store(keys, LISTED)
    assert "pkg/c.py" in sc.stale(sc.keys(LISTED))
    assert len(list(sc.CACHE.iterdir())) == 1  # a's only


def test_the_cache_is_not_inside_the_checkout():
    assert not sc.CACHE.is_relative_to(sc.ROOT)


def test_another_checkout_on_this_machine_finds_the_pass(repo, monkeypatch, tmp_path_factory):
    """Every new worktree checked all 146 listed paths again (1.65 GB): a pass is the machine's, and one branch's does not replace another's."""
    _check(LISTED)
    other = tmp_path_factory.mktemp("worktree")
    shutil.copytree(repo, other, dirs_exist_ok=True, ignore=shutil.ignore_patterns("passes"))
    monkeypatch.setattr(sc, "ROOT", other)
    monkeypatch.setattr(closure, "ROOT", other)
    assert _check(LISTED) == []
    (other / "pkg/c.py").write_text("z = 3\n")
    assert _check(LISTED) == ["pkg/c.py"]
    monkeypatch.setattr(sc, "ROOT", repo)
    monkeypatch.setattr(closure, "ROOT", repo)
    assert _check(LISTED) == []


def test_a_pass_unused_for_long_is_dropped_and_a_used_one_is_kept(repo):
    _check(LISTED)
    long_ago = sc.time.time() - sc.KEEP_S - 60
    for f in sc.CACHE.iterdir():
        os.utime(f, (long_ago, long_ago))
    assert _check(["pkg/a.py"]) == []  # asked for: kept from now
    (repo / "pkg/c.py").write_text("z = 3\n")
    assert _check(["pkg/c.py"]) == ["pkg/c.py"]  # a store: c's old pass goes
    assert len(list(sc.CACHE.iterdir())) == 2


def test_a_failing_file_under_a_listed_directory_fails_that_directory_again(repo, monkeypatch):
    """basedpyright reports files, not the listed directory: a directory with a diagnostic under it must not be stored as a pass
    (the first version stored every entry not named in the hits, so host/safety passed on the second run)."""
    (repo / "pkg/sub").mkdir()
    (repo / "pkg/sub/m.py").write_text("m = 1\n")
    dirs = ["pkg/sub", "pkg/c.py"]
    failing = {"pkg/sub/m.py"}
    calls: list[list[str]] = []

    def fake_check(strict, targets, cfg):
        calls.append(list(targets))
        return {f: ["1: boom"] for f in failing if any(f.startswith(t + "/") or f == t for t in targets)}

    monkeypatch.setattr(sg, "ROOT", repo)
    monkeypatch.setattr(sg, "check", fake_check)
    assert sg.check_types(dirs, [], {}) is True
    assert sg.check_types(dirs, [], {}) is True
    assert calls[1] == ["pkg/sub"]  # the c module passed and is kept; the directory failed, so it is checked again
    failing.clear()
    assert sg.check_types(dirs, [], {}) is False
    assert calls[2] == ["pkg/sub"]
    assert sg.check_types(dirs, [], {}) is False
    assert len(calls) == 3


def test_check_types_checks_only_the_stale_paths_and_stores_only_passes(repo, monkeypatch):
    calls: list[list[str]] = []
    failing = {"pkg/c.py"}

    def fake_check(strict, targets, cfg):
        calls.append(list(targets))
        return {p: ["1: boom"] for p in targets if p in failing}

    monkeypatch.setattr(sg, "ROOT", repo)
    monkeypatch.setattr(sg, "check", fake_check)
    assert sg.check_types(LISTED, [], {}) is True  # c fails: the gate fails
    assert calls == [LISTED]
    assert sg.check_types(LISTED, [], {}) is True  # a's pass is kept; c, which failed, is checked again
    assert calls[1] == ["pkg/c.py"]
    failing.clear()
    assert sg.check_types(LISTED, [], {}) is False  # c passes now and is stored
    assert calls[2] == ["pkg/c.py"]
    assert sg.check_types(LISTED, [], {}) is False
    assert len(calls) == 3  # every path kept: nothing checked, so no basedpyright run
