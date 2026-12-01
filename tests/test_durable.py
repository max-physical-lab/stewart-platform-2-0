"""core/durable.py: replace_file leaves the old file or the new one, never half, and no temporary file; fullsync flushes the directory.
test_one_atomic_replace: core/durable.py is the only module that renames over a file (every atomic write goes through it)."""

import ast
import os
from pathlib import Path

import pytest

from core import durable

ROOT = Path(__file__).resolve().parent.parent


def test_one_atomic_replace_implementation():
    hits = []
    for pkg in ("core", "host", "vision", "ident", "evals"):
        for p in sorted((ROOT / pkg).rglob("*.py")):
            if p == ROOT / "core" / "durable.py":
                continue
            for n in ast.walk(ast.parse(p.read_text(), str(p))):
                f = getattr(n, "func", None)
                if isinstance(n, ast.Call) and isinstance(f, ast.Attribute) and f.attr in ("replace", "rename") \
                        and isinstance(f.value, ast.Name) and f.value.id == "os":
                    hits.append(f"{p.relative_to(ROOT).as_posix()}:{n.lineno}")
    assert hits == [], "rename over a file outside core/durable.py (use durable.replace_file / write_file)"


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
