"""host.server --check (host/preflight.py): the deploy's "would this checkout serve?" — answered without a serial port or a session."""

import json
import subprocess
import sys

import pytest

from host.link import linkio
from host import machsel, preflight
from core import paths
from source import provenance


@pytest.fixture(autouse=True)
def state(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)

    def no_port(*a, **k):
        raise AssertionError("the check opened a serial port")
    monkeypatch.setattr(linkio.SerialTransport, "__init__", no_port)
    monkeypatch.setattr(provenance, "report", lambda path=None: ["rig.json          fresh abc (twin.build; `npm run build`)"])
    return tmp_path


def test_check_sim_ok_without_serial():
    r = preflight.check(machsel.parse("sim"))
    assert r["ok"], r["problems"]
    assert r["facts"]["robot_hash"] and "sim" in r["facts"]["services"]


def test_check_real_refuses_missing_calibration():
    r = preflight.check(machsel.parse("real:/dev/null"))
    assert not r["ok"] and any("no calibration" in p for p in r["problems"]), r["problems"]


def test_check_reports_stale_assets(monkeypatch):
    monkeypatch.setattr(provenance, "report", lambda path=None: ["motion_space.json  stale: rig.json abc (space; `npm run space`)"])
    r = preflight.check(machsel.parse("sim"))
    assert not r["ok"] and r["problems"] == ["stale asset: motion_space.json  stale: rig.json abc (space; `npm run space`) (deploy with --build-assets)"]


def test_check_reports_an_unwritable_state_dir(monkeypatch, tmp_path):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "file" / "state"))
    r = preflight.check(machsel.parse("sim"))
    assert not r["ok"] and any("not writable" in p for p in r["problems"])


def test_cli_exit_status(state):
    """The command line: real with no calibration exits 1 and prints the JSON (no port: /dev/null is never opened)."""
    out = subprocess.run([sys.executable, "-m", "host.server", "--check", "--machine", "real:/dev/null"], cwd=paths.ROOT,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 1, out.stderr[-800:]
    r = json.loads(out.stdout)
    assert not r["ok"] and any("no calibration" in p for p in r["problems"])
