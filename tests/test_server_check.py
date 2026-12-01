"""host.server --check (host/preflight.py): the deploy's "would this checkout serve?" — answered without a serial port or a session."""

import copy
import json
import subprocess
import sys

import pytest

from host.cal import calgeom
from host.link import linkio
from host import machsel, preflight
from core import paths
from core.rig import rig_of
from source import provenance

FLAT_CALIBRATION = {"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0, -1, -1, -1, 0, -1],
                    "zero": [0.01, -0.02, 0.0, 0.0, 0.0, 0.0], "current_ma": [3000] * 6,
                    "meta": {"measured": False, "note": "a flat file: the gate reads only its loadable shape and geometry stamp"}}


@pytest.fixture(autouse=True)
def state(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)

    def no_port(*a, **k):
        raise AssertionError("the check opened a serial port")
    monkeypatch.setattr(linkio.SerialTransport, "__init__", no_port)
    monkeypatch.setattr(provenance, "report", lambda path=None: ["rig.json          fresh abc (twin.build; `npm run build`)"])
    return tmp_path


def test_check_emu_ok_without_serial():
    r = preflight.check(machsel.parse("emu"))
    assert r["ok"], r["problems"]
    assert r["facts"]["robot_hash"] and "sim" in r["facts"]["services"]


def test_check_real_refuses_missing_calibration():
    r = preflight.check(machsel.parse("real:/dev/null"))
    assert not r["ok"] and any("no calibration" in p for p in r["problems"]), r["problems"]


def test_check_real_gates_the_geometry_stamp_against_the_rig(tmp_path, monkeypatch):
    """A calibration stamped for another geometry fails the deploy check (the hub would refuse it with geom_mismatch after the switch);
    the same file stamped for this rig passes."""
    other = copy.deepcopy(rig_of())
    for leg in other["legs"]:
        leg["crank_len"] += 5.0
    path = tmp_path / "calibration.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    path.write_text(json.dumps({**FLAT_CALIBRATION, "geom": calgeom.geom_of(other)}))
    r = preflight.check(machsel.parse("real:/dev/null"))
    assert not r["ok"] and any("[geom_mismatch]" in p for p in r["problems"]), r["problems"]
    path.write_text(json.dumps({**FLAT_CALIBRATION, "geom": calgeom.geom_of(rig_of())}))
    r = preflight.check(machsel.parse("real:/dev/null"))
    assert r["ok"], r["problems"]


def test_check_reports_stale_assets(monkeypatch):
    monkeypatch.setattr(provenance, "report", lambda path=None: ["motion_space.json  stale: rig.json abc (space; `npm run space`)"])
    r = preflight.check(machsel.parse("emu"))
    assert not r["ok"] and r["problems"] == ["stale asset: motion_space.json  stale: rig.json abc (space; `npm run space`) (deploy with --build-assets)"]


def test_check_reports_an_unwritable_state_dir(monkeypatch, tmp_path):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "file" / "state"))
    r = preflight.check(machsel.parse("emu"))
    assert not r["ok"] and any("not writable" in p for p in r["problems"])


def test_cli_exit_status(state):
    """The command line: real with no calibration exits 1 and prints the JSON (no port: /dev/null is never opened)."""
    out = subprocess.run([sys.executable, "-m", "host.server", "--check", "--machine", "real:/dev/null"], cwd=paths.ROOT,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 1, out.stderr[-800:]
    r = json.loads(out.stdout)
    assert not r["ok"] and any("no calibration" in p for p in r["problems"])
