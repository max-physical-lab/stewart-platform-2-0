"""A regenerable cache lives on felix's scratch drive while its guard passes, else at home: a drive that is missing or goes away mid-run, a
guard that is missing, or one macOS holds on a prompt (jobdesk#80) sends the write home; nothing crashes or waits."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from core import storage
from plant import mjb


@pytest.fixture
def drive(tmp_path: Path, monkeypatch):
    """A fake `ssd-vol`: the drive is the folder `drive`, there while the file `mounted` exists; it says the folder (made) or the fallback."""
    disk, flag, tool = tmp_path / "drive", tmp_path / "mounted", tmp_path / "ssd-vol"
    tool.write_text(f'#!/bin/sh\n[ -e {flag} ] && mkdir -p {disk}/$2 && echo {disk}/$2 || echo "$3"\n')
    tool.chmod(0o755)
    flag.touch()
    monkeypatch.setattr(storage, "SSD_VOL", tool)
    monkeypatch.setattr(storage, "PLACED", {})
    monkeypatch.delenv("SP2_MJB_CACHE", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return disk / "cache" / "sp2-mjb", flag, tmp_path / "home" / ".cache" / "sp2-mjb"


def test_the_cache_is_on_the_drive_while_it_is_there_and_at_home_once_it_is_gone(drive):
    there, flag, home = drive
    assert mjb.cache_dir() == there and there.is_dir()
    flag.unlink()  # unplugged mid-run: the folder goes with it, the next write goes home
    __import__("shutil").rmtree(there.parent.parent)
    assert mjb.cache_dir() == home


def test_no_guard_no_drive(drive, monkeypatch, tmp_path):
    _, _, home = drive
    monkeypatch.setattr(storage, "SSD_VOL", tmp_path / "nowhere")  # (a machine without butler: a cloud node, Linux)
    assert mjb.cache_dir() == home


def test_the_variable_wins_over_the_drive(drive, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_MJB_CACHE", str(tmp_path / "mine"))
    assert mjb.cache_dir() == tmp_path / "mine"


def test_a_guard_macos_holds_on_a_prompt_does_not_hold_the_caller(drive, tmp_path, monkeypatch):
    _, _, home = drive
    tool = tmp_path / "held"
    tool.write_text("#!/bin/sh\nexec sleep 30\n")  # (the opendir of jobdesk#80: 0 % CPU, for ever)
    tool.chmod(0o755)
    monkeypatch.setattr(storage, "SSD_VOL", tool)
    monkeypatch.setattr(storage, "ASK_S", 0.3)
    t0 = time.monotonic()
    assert mjb.cache_dir() == home
    assert mjb.cache_dir() == home  # not asked again: one wait per process
    assert time.monotonic() - t0 < 2.0


def test_a_check_of_the_drive_in_use_that_is_held_sends_the_write_home(drive, monkeypatch):
    there, flag, home = drive
    assert mjb.cache_dir() == there
    monkeypatch.setattr(storage, "ASK_S", 0.3)
    flag.unlink()  # (the guard now says home)
    monkeypatch.setattr(Path, "is_dir", lambda self: time.sleep(30))
    t0 = time.monotonic()
    assert mjb.cache_dir() == home and time.monotonic() - t0 < 2.0
