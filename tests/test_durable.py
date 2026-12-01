"""core/durable.py: replace_file leaves the old file or the new one, never half, and no temporary file; fullsync flushes the directory.
test_one_atomic_replace: core/durable.py is the only module that renames over a file (every atomic write goes through it)."""

import ast
import os
from pathlib import Path

import pytest

from core import durable

ROOT = Path(__file__).resolve().parent.parent
RENAME_ATTRS = {"rename", "renames"}  # Path.rename, os.rename, os.renames: any receiver
MOVE_NAMES = {"replace", "rename", "renames", "move"}  # names imported from os or shutil


def _production_files():
    """Every production .py of the checkout: no tests, no hidden (.claude, .git) or virtual-env directories."""
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if any(part.startswith(".") or part in ("tests", "node_modules") for part in rel.parts):
            continue
        yield rel


def _rename_calls(tree: ast.AST):
    """A rename over a file: Path.replace(target) (one argument: str.replace takes two, dataclasses.replace is excluded by its receiver),
    any .rename/.renames, os.replace, shutil.move, and a name imported from os or shutil and called."""
    imported = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module in ("os", "shutil")
                for a in n.names if a.name in MOVE_NAMES}
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Attribute):
            recv = f.value.id if isinstance(f.value, ast.Name) else None
            if f.attr in RENAME_ATTRS or (f.attr == "replace" and recv == "os") or (f.attr == "move" and recv == "shutil"):
                yield n
            elif f.attr == "replace" and len(n.args) == 1 and not n.keywords and recv != "dataclasses":
                yield n
        elif isinstance(f, ast.Name) and f.id in imported:
            yield n


def test_one_atomic_replace_implementation():
    hits = []
    for rel in _production_files():
        if rel.as_posix() == "core/durable.py":
            continue
        tree = ast.parse((ROOT / rel).read_text(), str(rel))
        hits += [f"{rel.as_posix()}:{n.lineno}" for n in _rename_calls(tree)]
    assert hits == [], "rename over a file outside core/durable.py (use durable.replace_file / write_file / AtomicWriter): " + ", ".join(hits)


def test_round_trip_replaces_the_whole_file(tmp_path):
    p = tmp_path / "state.json"
    p.write_bytes(b"old, longer than the new")
    durable.replace_file(p, b"new")
    assert p.read_bytes() == b"new"
    assert os.listdir(tmp_path) == ["state.json"]


def test_a_failed_replace_keeps_the_old_file_and_removes_the_temporary(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    p.write_bytes(b"old")

    def boom(*_):
        raise OSError("power cut")

    monkeypatch.setattr(durable.os, "replace", boom)
    with pytest.raises(OSError):
        durable.replace_file(p, b"new")
    monkeypatch.undo()
    assert p.read_bytes() == b"old" and os.listdir(tmp_path) == ["state.json"]


def test_fullsync_flushes_the_directory_after_the_rename(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    flushed = []
    monkeypatch.setattr(durable, "fsync_dir", lambda d: flushed.append(d))
    durable.replace_file(p, b"x")
    assert flushed == [tmp_path]
    durable.replace_file(p, b"y", fullsync=False)
    assert flushed == [tmp_path]


def test_exclusive_never_replaces_an_existing_target(tmp_path):
    p = tmp_path / "rec.json"
    p.write_bytes(b"first")
    with pytest.raises(FileExistsError):
        durable.replace_file(p, b"second", exclusive=True)
    assert p.read_bytes() == b"first" and os.listdir(tmp_path) == ["rec.json"]
    durable.replace_file(tmp_path / "new.json", b"x", exclusive=True)
    assert (tmp_path / "new.json").read_bytes() == b"x" and sorted(os.listdir(tmp_path)) == ["new.json", "rec.json"]


def test_an_existing_target_keeps_its_mode_and_a_new_file_is_0644(tmp_path):
    p = tmp_path / "m.json"
    p.write_bytes(b"a")
    os.chmod(p, 0o600)
    durable.replace_file(p, b"b")
    assert p.stat().st_mode & 0o777 == 0o600
    q = tmp_path / "n.json"
    durable.replace_file(q, b"c")
    assert q.stat().st_mode & 0o777 == 0o644


def test_abort_leaves_no_temporary_and_no_target(tmp_path):
    p = tmp_path / "x.bin"
    w = durable.AtomicWriter(p)
    w.f.write(b"partial")
    w.abort()
    assert os.listdir(tmp_path) == []


def test_a_refused_full_sync_falls_back_to_fsync(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(durable.fcntl, "fcntl", lambda fd, cmd: (_ for _ in ()).throw(OSError("exFAT")))
    monkeypatch.setattr(durable.os, "fsync", lambda fd: calls.append(fd))
    durable.fsync_dir(tmp_path)
    assert len(calls) == 1
