"""vision/camowner.py and the usb gate in vision/cli.open_source: a live owner refuses usb:<i> and is named; a dead pid is no
owner; the note is the owner's to remove (a process removes only its own)."""

import json
import os
import subprocess
import sys

import pytest

from vision import camowner, cli


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    p = camowner.CAMERA.path()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()  # reaped: the pid is gone
    return proc.pid


def test_a_live_owner_refuses_usb_and_names_it(owner):
    owner.write_text(
        json.dumps({"pid": os.getppid(), "label": "camd", "device": "usb:0", "since": 0})
    )  # the parent: alive, not us
    with pytest.raises(SystemExit, match="camera owned by camd pid"):
        cli.open_source("usb:0")


def test_a_dead_owner_is_no_owner(owner, monkeypatch):
    owner.write_text(json.dumps({"pid": dead_pid(), "label": "camd", "device": "usb:0", "since": 0}))
    monkeypatch.setattr(cli, "UsbSource", lambda *a, **k: "opened")
    assert cli.open_source("usb:0") == "opened"


def test_our_own_note_is_no_refusal(owner, monkeypatch):
    owner.write_text(json.dumps({"pid": os.getpid(), "label": "camd", "device": "usb:0", "since": 0}))
    monkeypatch.setattr(cli, "UsbSource", lambda *a, **k: "opened")
    assert cli.open_source("usb:0") == "opened"


def test_claim_writes_our_note_and_release_removes_only_ours(owner):
    camowner.claim("usb:0")
    note = camowner.read()
    assert note is not None and note["pid"] == os.getpid() and note["device"] == "usb:0"
    owner.write_text(json.dumps({"pid": os.getppid(), "label": "camd", "device": "usb:0", "since": 0}))
    camowner.release()
    assert owner.exists()  # another live process's note is never removed
    owner.write_text(json.dumps({"pid": os.getpid(), "label": "camd", "device": "usb:0", "since": 0}))
    camowner.release()
    assert not owner.exists()
