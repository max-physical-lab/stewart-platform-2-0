"""host.server --check (host/tools/preflight.py): the deploy's "would this checkout serve?" — answered without a serial port or a session."""

import copy
import json
import subprocess
import sys

import pytest

from host.link import calgeom
from host.session import machsel
from host.tools import preflight
from tests import built, rtstub
from core import paths, stateformat
from source import assetsfresh, provenance

FLAT_CALIBRATION = {
    "version": 1,
    "legmap": [1, 2, 3, 4, 5, 6],
    "sign": [1] * 6,
    "turns": [0, -1, -1, -1, 0, -1],
    "zero": [0.01, -0.02, 0.0, 0.0, 0.0, 0.0],
    "current_ma": [3000] * 6,
    "meta": {"measured": False, "note": "a flat file: the gate reads only its loadable shape and geometry stamp"},
}


@pytest.fixture(autouse=True)
def state(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)
    # Preflight and its CLI child both check the real daemon; use the current build, never a stand-in.
    monkeypatch.setenv("SP2_DAEMON_BIN", str(rtstub.sp2_daemon_binary()))

    def no_port(*a, **k):
        raise AssertionError("the check opened a serial port")

    from host.rtclient.machine import RtMachine

    monkeypatch.setattr(RtMachine, "open", no_port)
    monkeypatch.setattr(
        provenance, "report", lambda path=None: ["rig.json          fresh abc (twin.build; `npm run build`)"]
    )
    monkeypatch.setattr(
        assetsfresh, "stale", lambda xml=None, delivery=None: None
    )  # the push gate's checks are the build's: these tests judge the rest
    return tmp_path


def rig() -> dict:
    """rig JSON as the file is read (not through the module under test: the test must fail by assertion where the check is missing)."""
    return built.fresh_rig()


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
    other = copy.deepcopy(rig())
    for leg in other["legs"]:
        leg["crank_len"] += 5.0
    path = tmp_path / "calibration.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    path.write_text(json.dumps({**FLAT_CALIBRATION, "geom": calgeom.geom_of(other)}))
    r = preflight.check(machsel.parse("real:/dev/null"))
    assert not r["ok"] and any("[geom_mismatch]" in p for p in r["problems"]), r["problems"]
    path.write_text(json.dumps({**FLAT_CALIBRATION, "geom": calgeom.geom_of(rig())}))
    r = preflight.check(machsel.parse("real:/dev/null"))
    assert r["ok"], r["problems"]


def test_check_refuses_a_camera_the_machine_cannot_have():
    """The camera spec is judged by the run path's own check (host/served/realsensor.py check_spec): the emulator's camera on a real
    machine, and a spec that is not one of vision/cli.parse's forms, both fail the check; `emu` on the emulator passes."""
    r = preflight.check(machsel.parse("real:/dev/null"), camera="emu")
    assert not r["ok"] and any("--machine emu" in p for p in r["problems"]), r["problems"]
    r = preflight.check(machsel.parse("emu"), camera="bogus")
    assert not r["ok"] and any("bogus" in p for p in r["problems"]), r["problems"]
    assert preflight.check(machsel.parse("emu"), camera="emu")["ok"]


def test_check_refuses_an_unknown_rig(monkeypatch):
    monkeypatch.setenv("SP2_RIG", "bogus")
    r = preflight.check(machsel.parse("emu"))
    assert not r["ok"] and any("SP2_RIG" in p for p in r["problems"]), r["problems"]


def test_check_reports_stale_assets(monkeypatch):
    monkeypatch.setattr(
        provenance, "report", lambda path=None: ["motion_space.json  stale: rig.json abc (space; `npm run space`)"]
    )
    r = preflight.check(machsel.parse("emu"))
    assert not r["ok"] and r["problems"] == [
        "stale asset: motion_space.json  stale: rig.json abc (space; `npm run space`) (deploy with --build-assets)"
    ]


def test_check_reports_an_unwritable_state_dir(monkeypatch, tmp_path):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "file" / "state"))
    r = preflight.check(machsel.parse("emu"))
    assert not r["ok"] and any("not writable" in p for p in r["problems"])


def test_check_refuses_a_state_folder_of_a_newer_format(state):
    """The version a deploy is about to start judges the folder it will serve: files of its own format or an older one pass (no number: from
    before there was one), a newer one's are refused and left alone."""
    number = state / stateformat.NAME
    for held in (None, stateformat.FORMAT - 1, stateformat.FORMAT):
        if held is not None:
            number.write_text(f"{held}\n")
        assert preflight.check(machsel.parse("emu"))["ok"], held
    number.write_text(f"{stateformat.FORMAT + 1}\n")
    r = preflight.check(machsel.parse("emu"))
    assert not r["ok"] and len(r["problems"]) == 1 and f"of format {stateformat.FORMAT + 1}" in r["problems"][0]
    assert number.read_text() == f"{stateformat.FORMAT + 1}\n"


def test_cli_exit_status(state):
    """The command line: real with no calibration exits 1 and prints the JSON (no port: /dev/null is never opened)."""
    out = subprocess.run(
        [sys.executable, "-m", "host.server", "--check", "--machine", "real:/dev/null"],
        cwd=paths.ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 1, out.stderr[-800:]
    r = json.loads(out.stdout)
    assert not r["ok"] and any("no calibration" in p for p in r["problems"])
