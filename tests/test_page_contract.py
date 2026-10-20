"""The host -> page /ws contract (audit A59): the paths the control page reads from hello and frame exist and are
finite in a real session's messages, and the enumerations the page repeats match the host's. The page swallows a
missing field (`?? null`), so a rename here would otherwise pass every test and break the screen."""

import json
import math
import re
import subprocess
from pathlib import Path

import pytest

from host import launch, report
from host.live import MODES, Live

ROOT = Path(__file__).resolve().parents[1]

HELLO_NUMBERS = ["rate", "f5Hz", "clearWait", "rpmMax", "torqueShare", "ratio", "sim.plateTop", "sim.hand.flick", "sim.hand.pushS",
                 "sim.kMax", "sim.k", "sim.landed_mm", "sim.dwell", "balance.settle", "balance.tiltMax"]
HELLO_PRESENT = ["build", "scripts", "mode", "power", "home", "space", "crank", "balance.target", "sim.balls", "sim.kind", "sim.drop",
                 "sim.paused", "sim.disturb"]


def at(m, path):
    for k in path.split("."):
        assert isinstance(m, dict) and k in m, f"missing {path} at {k}"
        m = m[k]
    return m


@pytest.fixture(scope="module")
def session(rig_json):
    live = Live(rig_json, lambda m: None, powered=True, seed=5)
    live.runner.advance(0.3)
    live._power()
    return json.loads(json.dumps(report.hello(live))), json.loads(json.dumps(report.frame(live)))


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
    for p in ["host", "host.power", "sim", "sim.paused", "sim.disturb"]:
        at(frame, p)


def test_the_pages_word_defaults_are_the_hosts():
    """web/control/hostwords.js holds the numbers a page says before hello: each default must be the host's value
    (hello sends the host's, so a page only differs before the first hello, and then it should not be a copy)."""
    from host import firmware
    from host.world import FLICK, PUSH_S

    src = (ROOT / "web/control/hostwords.js").read_text()
    words = re.search(r"words = \{([^}]*)\}", src)
    assert words is not None
    default = {k: float(v) for k, v in re.findall(r"(\w+):\s*([\d.]+)", words.group(1))}
    assert default["f5Hz"] == round(1 / firmware.TICK)  # hello's f5Hz: the F5 timer (host/fwsend.py TICK)
    assert math.isclose(default["clearWait"], firmware.CLEAR_WAIT, rel_tol=1e-9)  # 0x3D to enabled again
    assert default["flick"] == FLICK and default["pushS"] == PUSH_S  # host/world.py


def test_the_pages_enumerations_are_the_hosts():
    js = ("Promise.all([import('./web/control/plan.js'), import('./web/control/catch/throwspec.js')])"
          ".then(([a, b]) => console.log(JSON.stringify({ modes: a.MODES, by: b.BY })))")
    out = subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    page = json.loads(out)
    assert set(page["modes"]) == set(MODES)
    assert set(page["by"]) == set(launch.MODES) | {"rest"}
