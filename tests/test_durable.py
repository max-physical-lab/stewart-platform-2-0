"""core/durable.py: replace_file leaves the old file or the new one, never half, and no temporary file; fullsync flushes the directory."""

import os

import pytest

from core import durable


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
