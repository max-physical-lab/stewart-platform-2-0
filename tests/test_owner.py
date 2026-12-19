"""core/owner.py: the serial port's owner note. The loser of the port names the winner; a dead owner's note is no owner; a
bench tool refuses a held port; only the owner removes its note. Pure (a pty for the port, a sleeping child for another live pid)."""

import json
import os
import subprocess
import sys
import time

import pytest
import serial  # noqa: F401 (pyserial is required: a missing one fails this module, never skips)

from core import owner
from hwc.ops import owner as impl


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))


@pytest.fixture
def other():
    """Another live process, as the owner a note can name."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield p.pid
    p.kill()
    p.wait()


def _note(pid, label="host.server real:/dev/x", device="/dev/x"):
    owner.path().parent.mkdir(parents=True, exist_ok=True)
    owner.path().write_text(
        json.dumps({"pid": pid, "label": label, "device": device, "since": time.time(), "git": None})
    )


def test_lsof_names_are_parsed_without_this_process(monkeypatch):
    out = f"p{os.getpid()}\ncself\np77\ncnode\nf5\n"
    monkeypatch.setattr(impl, "lsof_seen", {})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out))
    assert impl.lsof("/dev/x") == [(77, "node")]


def test_stale_pidfile_ignored():
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    _note(dead.pid)
    assert owner.read() is None and owner.describe() == "no owner on record"
    owner.claim("/dev/y", "bench.jog")  # a dead owner's note does not stop a claim
    assert (owner.read() or {}).get("label") == "bench.jog"
    owner.path().write_text("{half")
    assert owner.read() is None


def test_bench_refuses_when_owned(other):
    _note(other)
    with pytest.raises(owner.Owned, match=f"pid {other}"):
        owner.claim("/dev/x", "bench.jog")
    with pytest.raises(SystemExit, match=f"owned by host.server real:/dev/x pid {other}"):
        owner.refuse_if_owned("bench.jog", "reflash to the bridge image only after it is released")
    owner.refuse_if_owned("ident.camlatency", "-", device="/dev/another")  # another port: not the G474's


def test_release_only_removes_own(other):
    _note(other)
    owner.release()
    assert owner.path().exists(), "another's note stays"
    owner.path().unlink()
    owner.claim("/dev/x", "host.server real:/dev/x")
    assert (owner.read() or {}).get("pid") == os.getpid()
    owner.refuse_if_owned("bench.jog", "-")  # this process's own: no refusal
    owner.release()
    assert not owner.path().exists()
