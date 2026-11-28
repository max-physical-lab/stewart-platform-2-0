"""The G474's second openers refuse a port the hub holds (13 §A3): bench.fwlog and the bridge tools (bench/bridge.py: jog, gaps,
load, protection) say who holds it before they open it. Pure: a note naming a live child process, no port opened."""

import json
import subprocess
import sys
import time

import pytest

from host import owner


@pytest.fixture
def held(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    owner.path().parent.mkdir(parents=True, exist_ok=True)
    owner.path().write_text(json.dumps({"pid": p.pid, "label": "host.server real:/dev/x", "device": "/dev/x", "since": time.time()}))
    yield p.pid
    p.kill()
    p.wait()


def test_fwlog_refuses_when_owned(held):
    pytest.importorskip("serial")
    from bench.fwlog import read_log

    with pytest.raises(SystemExit, match=f"pid {held}.*host.client fw log"):
        read_log("/dev/x", wait=0.1)


def test_bench_bridge_refuses_when_owned(held):
    pytest.importorskip("serial")
    from bench.bridge import Bridge

    with pytest.raises(SystemExit, match=f"bench bridge: the serial port is owned by host.server real:/dev/x pid {held}"):
        Bridge("/dev/x")
