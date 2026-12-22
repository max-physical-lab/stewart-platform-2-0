"""#214: a unit that is itself a primitive (a def named as one, e.g. caltrim.trim) is a writer whatever its body calls. Dropping its Stop
admission (the commit) must leave it an unguarded writer, which the exact-list test then reports. Before this the guard saw only the calls in
a body: a trim whose memory write called no primitive was no writer at all, and its commit could go with the guard green."""

from __future__ import annotations

import ast

from tests import test_write_path_guard as guard


def test_a_trim_with_its_commit_removed_is_an_unguarded_writer(tmp_path, monkeypatch):
    rel = "host/calrun/caltrim.py"
    src = (guard.ROOT / rel).read_text()
    tree = ast.parse(src)
    commits = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "live.stops.commit"]
    assert len(commits) == 1, "expected exactly one trim admission"
    commit = commits[0]
    assert ast.unparse(commit.args[2]) == "write"
    commit.func, commit.args, commit.keywords = commit.args[2], [], []
    mutated = ast.unparse(tree)
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text(mutated)
    monkeypatch.setattr(guard, "ROOT", tmp_path)
    monkeypatch.setattr(guard, "SCANNED", [rel])
    for kept in (
        "_FACTS",
        "_WRITERS",
    ):  # the tree's own derivation, kept per process: it must not answer here, nor this one there
        monkeypatch.setattr(guard, kept, None)
    found = guard.writers_by_unit()
    assert found.get((rel, "trim")) is False, f"caltrim.trim without its commit is not an unguarded writer: {found}"


def test_the_real_caltrim_trim_is_a_guarded_writer():
    """The trim's memory write is admitted by its Stop check (the commit under the runner's lock): the guard sees that commit."""
    assert guard.writers_by_unit()[("host/calrun/caltrim.py", "trim")] is True


def test_each_backend_requires_both_admitted_calibration_callers():
    from tests import guard_proof

    restore = {("host/calrun/calwrites.py", "restore")}
    publish = {("host/calrun/calcurrent.py", "_publish")}
    for backend in ("host/rtclient/machine.py",):
        key = (backend, "set_calib")
        kind = guard.PROVEN[key]
        assert guard_proof.proven(kind, *key, restore, publish)
        assert not guard_proof.proven(kind, *key, set(), publish)
        assert not guard_proof.proven(kind, *key, restore, set())
