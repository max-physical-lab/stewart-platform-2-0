"""The host -> page /ws contract (audit A59): the simulated machine's hello and frame (the emulator served as the hub serves it:
host/served/reallive.py) pass hwc's contract (hwc.wire.check: hwc/1's required keys, against the robot.json the rig reads as:
host/robotjson.py), the paths this machine's control page reads beside them exist and are finite, and the enumerations the page
repeats match the host's. The page swallows a missing field (`?? null`), so a rename here would otherwise pass every test and break
the screen. Loads the simulator twice (the twin, the emulator's plant): in the lane with n = 2."""

import json
import math
import os
import re
import subprocess
import time
from pathlib import Path

import pytest
from hwc import wire
from hwc.robot import validate_robot
from hwc.serve.lease import Lease

from host import launch, machsel, robotjson
from host.modereg import MODES
from host.opening import Opening
from host.policy import REAL_POLICY
from host.served import reallive

ROOT = Path(__file__).resolve().parents[1]

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)
HELLO_NUMBERS = ["rate.ctrl_hz", "rate.frame_hz", "k", "f5Hz", "clearWait", "rpmMax", "torqueShare", "ratio", "sim.plateTop", "sim.hand.flick", "sim.hand.pushS",
                 "sim.kMax", "sim.k", "sim.landed_mm", "sim.dwell", "balance.tiltMax"]
HELLO_PRESENT = ["build", "scripts", "mode", "power", "home", "space", "crank", "balance.target", "sim.balls", "sim.kind", "sim.drop",
                 "sim.paused", "sim.disturb", "kind", "machine", "machineInfo.kind", "machineInfo.rig", "verbs", "leaseRenewS", "powerWords",
                 "powerForceable",
                 "readiness.modes"]


def at(m, path):
    for k in path.split("."):
        assert isinstance(m, dict) and k in m, f"missing {path} at {k}"
        m = m[k]
    return m


@pytest.fixture(scope="module")
def session():
    out: list = []
    live = reallive.build(machsel.parse("emu"), Opening(SCALE, camera="emu"), out.append, Lease(REAL_POLICY))
    live.start()
    live.gate.watch(True)
    try:
        end = time.monotonic() + 120
        while not any(m.get("type") == "frame" and "sim" in m for m in list(out)):  # the emulator's first world report is in
            assert time.monotonic() < end, "no frame with the simulated world"
            time.sleep(0.05)
        frame = next(m for m in list(out) if m.get("type") == "frame" and "sim" in m)
        yield json.loads(json.dumps(live.hello())), json.loads(json.dumps(frame))
    finally:
        live.stop()


def test_hello_and_frame_pass_hwcs_contract(session, rig_json):
    hello, frame = session
    robot = robotjson.robot_of(rig_json)
    assert wire.check(hello, frame, robot) == []
    assert not validate_robot(robot), "host/robotjson.py must read the rig as a valid hwc.robot/1"
    assert hello["proto"] == "hwc/1" and hello["scene"] == "default" and len(hello["joints"]) == len(frame["q"]) == 36
    assert [m["name"] for m in hello["modes"]] == list(MODES) and hello["mode"] in MODES and frame["mode"] == hello["mode"]
    assert len(frame["base"]["pose"]) == 6 and frame["paused"] is False and frame["k"] == hello["k"]


def test_hello_has_every_path_the_page_reads(session):
    hello, _ = session
    for p in HELLO_NUMBERS:
        v = at(hello, p)
        assert isinstance(v, (int, float)) and math.isfinite(v), p
    for p in HELLO_PRESENT:
        assert at(hello, p) is not None, p
    assert len(hello["crank"]) == 6 and all({"min", "max"} <= set(c) for c in hello["crank"])
    assert len(hello["space"]) == 2 and len(hello["home"]) == 6


def test_frame_has_the_sections_the_page_reads(session):
    _, frame = session
    assert frame["type"] == "frame"
    for p in ["host", "host.power", "sim", "sim.disturb", "t", "q", "base.pose", "paused", "k", "rt", "lease", "power_can", "machine"]:
        at(frame, p)


def test_the_pages_word_defaults_are_the_hosts():
    """web/control/hostwords.js holds the numbers a page says before hello: each default must be the host's value
    (hello sends the host's, so a page only differs before the first hello, and then it should not be a copy)."""
    from host.link.fwcfg import const
    from host.world import FLICK, PUSH_S

    src = (ROOT / "web/control/hostwords.js").read_text()
    words = re.search(r"words = \{([^}]*)\}", src)
    assert words is not None
    default = {k: float(v) for k, v in re.findall(r"(\w+):\s*([\d.]+)", words.group(1))}
    assert default["f5Hz"] == round(1 / const("TICK"))  # hello's f5Hz: the F5 timer (fw_cfg.h FW_TICK)
    assert math.isclose(default["clearWait"], const("CLEAR_WAIT"), rel_tol=1e-9)  # 0x3D to enabled again
    assert default["flick"] == FLICK and default["pushS"] == PUSH_S  # host/world.py


def test_the_pages_enumerations_are_the_hosts(session):
    """The control page's modes are hello.modes (plan.js modeNames: no copy of them); its throw-spec keys are launch.LAUNCH_MODES."""
    hello, _ = session
    js = ("Promise.all([import('./web/control/plan.js'), import('./web/control/catch/throwspec.js')])"
          ".then(([a, b]) => { const hello = JSON.parse(process.argv[1]); console.log(JSON.stringify({ modes: a.modeNames(hello), by: b.BY })); })")
    out = subprocess.run(["node", "-e", js, json.dumps({"modes": hello["modes"]})], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    page = json.loads(out)
    assert page["modes"] == list(MODES)
    assert set(page["by"]) == set(launch.LAUNCH_MODES) | {"rest"}


def test_the_force_codes_are_the_hosts_release_guard(session):
    """hello.powerForceable is host/safety/powerrules.py RELEASE_GUARD (web/control/power.js keeps no list of its own; reads_none among them),
    and tests/control_power.test.mjs's hello sends that same list."""
    from host.safety.powerrules import RELEASE_GUARD

    hello, _ = session
    assert hello["powerForceable"] == sorted(RELEASE_GUARD) and "reads_none" in hello["powerForceable"]
    assert "GUARD" not in re.sub(r"RELEASE_GUARD", "", (ROOT / "web/control/power.js").read_text())
    m = re.search(r"const FORCEABLE = (\[[^\]]*\]);", (ROOT / "tests/control_power.test.mjs").read_text())
    assert m and json.loads(m.group(1).replace("'", '"')) == hello["powerForceable"]
