"""The host -> page /ws contract: the simulated machine's hello and frame (the emulator served as the hub serves it:
host/served/reallive.py) pass hwc's contract (hwc.wire.check: hwc/1's required keys, against the robot JSON the rig reads as:
host/rules/robotjson.py); the consumer keys beside them (hello's extensions, frame's host and sim blocks) match host/schema/page.schema.json,
which is the one list of what the page reads; and every read path in web/ exists in that schema or in hwc/1's core. The page swallows
a missing field (`?? null`), so a rename here would otherwise pass every test and break the screen. Loads the simulator twice (the
twin, the emulator's plant): in the lane with n = 2."""

import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from hwc import schemas, wire
from hwc.robot import validate_robot
from hwc.serve.lease import Lease
from jsonschema import Draft202012Validator

from host.world import launch
from host.session import machsel
from host.rules import robotjson
from host.contract.modereg import MODES
from host.rules.opening import Opening
from host.session.policy import REAL_POLICY
from host.served import reallive, realscripts
from tests.helpers import routine_cmd

# every web/ script (fnmatch: * crosses folders): the hello and frame reads are scanned over all of web/, the host reads over web/control
# (instruments, balls, camera); a change to any of them selects this test (source/affected.py), so a dead read fails the push gate
SELECTED_BY = ("web/*.js",)
ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "host/schema/page.schema.json").read_text())

STALL_S = 120.0  # s with no new message at all before a wait is a failure: a loaded machine still makes progress, a stuck emulator does not


class Stall:
    """A wait bounded by progress rather than by a wall-clock deadline: `tick(key, why)` fails only when `key` has not changed for
    STALL_S. The key is what the wait is about: the message count for a wait on frames, the drive state for a wait on the drives (a
    frame count keeps moving while a machine that never comes on streams, so it cannot time that wait). `clock` is injectable so the
    rule itself is tested without sleeping."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock, self.key, self.at = clock, _UNSET, clock()

    def tick(self, key: object, why: str) -> None:
        if key != self.key:
            self.key, self.at = key, self.clock()
        assert self.clock() - self.at < STALL_S, why


_UNSET = object()


SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)


def errors(definition: str, doc) -> list[str]:
    """Every violation of `doc` against one $defs entry of page.schema.json, as `json-path: message` lines (none: it passes)."""
    v = Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{definition}"})
    return [f"{e.json_path}: {e.message}" for e in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))]


@pytest.fixture(scope="module")
def session():
    """(hello, a frame with the simulated world, the live session, its frames' list, its lease)."""
    out: list = []
    lease = Lease(REAL_POLICY)
    live = reallive.build(machsel.parse("emu"), Opening(SCALE, camera="emu", powered=True), out.append, lease)
    live.start()
    live.gate.watch(True)
    try:
        stall = Stall()
        while not any(m.get("type") == "frame" and "sim" in m for m in list(out)):  # the emulator's first world report is in
            stall.tick(len(out), "no frame with the simulated world")
            time.sleep(0.05)
        frame = next(m for m in list(out) if m.get("type") == "frame" and "sim" in m)
        yield json.loads(json.dumps(live.hello())), json.loads(json.dumps(frame)), live, out, lease
    finally:
        live.stop()


def test_hello_and_frame_pass_hwcs_contract(session, rig_json):
    hello, frame = session[:2]
    robot = robotjson.robot_of(rig_json)
    assert wire.check(hello, frame, robot) == []
    assert not validate_robot(robot), "host/rules/robotjson.py must read the rig as a valid hwc.robot/1"
    assert hello["proto"] == "hwc/1" and hello["scene"] == "default" and len(hello["joints"]) == len(frame["q"]) == 36
    assert [m["name"] for m in hello["modes"]] == list(MODES) and hello["mode"] in MODES and frame["mode"] == hello["mode"]
    assert len(frame["base"]["pose"]) == 6 and frame["paused"] is False and frame["k"] == hello["k"]


def test_hello_extension_matches_the_schema(session):
    hello, _ = session[:2]
    assert errors("hello_ext", hello) == []
    assert "sim" in hello, "the emulated machine's hello carries hello.sim"


def test_frame_extension_matches_the_schema(session):
    _, frame = session[:2]
    assert errors("frame_ext", frame) == []
    assert frame["type"] == "frame"


def _move_home(live, out) -> None:
    """A routine starts from home: take the Move there (its own certified command) and wait for the plate to land."""
    assert live.command({"type": "move", "target": list(live.session.ready()[0].home), "speed": 1.0}, 7) is True
    stall = Stall()
    while realscripts.at_home(live.session) is not None or live.started_by is not None:
        stall.tick(len(out), "the plate did not reach home")
        time.sleep(0.05)


def test_a_running_script_frame_matches_the_schema(session):
    """A script run through the emulated session (its frames say frame.host.script while it runs): every frame that comes meanwhile
    validates, one of them with script non-null, then the run is stopped. The Go's move and the certifying keys have no run here; their
    shapes are checked by the schema's own properties (and the static scan below)."""
    _, _, live, out, lease = session
    lease.take(7, {"type": "claim"})
    since = len(out)
    assert live.command({"type": "power", "action": "enable"}, 7) is True  # a script runs on enabled drives
    stall = Stall()
    while (state := live.session.machine.status().state) != "on":  # the live machine starts cold: Enable is answered before the drives are on
        stall.tick(
            state, f"the drives did not come on (stuck at {state!r}; hold: {live.session.machine.hold_enable!r})"
        )  # keyed on the state: frames keep arriving whether or not the drives come on
        time.sleep(0.05)
    _move_home(live, out)
    assert live.command(routine_cmd(), 7) is True
    checked, running, idx = 0, False, since
    stall = Stall()
    while not running:
        msgs = list(out)
        stall.tick(len(msgs), "no frame with frame.host.script")
        refused = [m for m in msgs[since:] if m.get("type") == "refused"]
        assert not refused, refused
        for m in msgs[idx:]:
            if m.get("type") != "frame":
                continue
            doc = json.loads(json.dumps(m))
            assert errors("frame_ext", doc) == [], doc["host"].get("script")
            checked += 1
            running = running or doc["host"]["script"] is not None
        idx = len(msgs)
        time.sleep(0.05)
    assert checked >= 1 and running
    assert live.command({"type": "stopScript"}, 7) is True
    lease.leave(7)


def test_the_pages_word_defaults_hold_no_copy_of_the_host():
    """web/control/hostwords.js: the host's numbers are null until hello (setWords), and a word then shows '–'; no literal copy.
    The values hello sends are pinned by test_hello_extension_matches_the_schema (f5Hz, clearWait, sim.hand.*)."""
    src = (ROOT / "web/control/hostwords.js").read_text()
    words = re.search(r"words = \{([^}]*)\}", src)
    assert words is not None
    fields = re.findall(r"(\w+):\s*(\S+?)\s*(?=,|$)", words.group(1))
    assert {k for k, _ in fields} == {"f5Hz", "clearWait", "flick", "pushS"}
    assert all(v == "null" for _, v in fields), fields


def test_the_pages_enumerations_are_the_hosts(session):
    """The control page's modes are hello.modes (plan.js modeNames: no copy of them); its throw-spec keys are launch.LAUNCH_MODES."""
    hello, _ = session[:2]
    js = (
        "Promise.all([import('./web/control/plan.js'), import('./web/control/catch/throwspec.js')])"
        ".then(([a, b]) => { const hello = JSON.parse(process.argv[1]); console.log(JSON.stringify({ modes: a.modeNames(hello), by: b.BY })); })"
    )
    out = subprocess.run(["node", "-e", js, json.dumps({"modes": hello["modes"]})], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    page = json.loads(out)
    assert page["modes"] == list(MODES)
    assert set(page["by"]) == set(launch.LAUNCH_MODES) | {"rest"}


# ---- the static scan: every read of the page's hello and frame keys exists in the contract ----

READ_HELLO = re.compile(r"\bhello\??((?:\??\.[A-Za-z_]\w*)+)")  # hello.sim.kMax; the page names the hello object so (comments too)
READ_FRAME = re.compile(r"\b(?:frame|f)\??\.((?:host|sim)\b(?:\??\.[A-Za-z_]\w*)*)")  # frame.host.link, the page's f.sim.kind


def _chains(pattern, text: str) -> list[list[str]]:
    return [[k for k in re.split(r"\??\.", m.group(1)) if k] for m in pattern.finditer(text)]


def _deref(node: dict) -> dict:
    while "$ref" in node:
        node = SCHEMA["$defs"][node["$ref"].rsplit("/", 1)[1]]
    return node


def _exists(node: dict, parts: list[str]) -> bool:
    """True when the schema names the path `parts`. A node without `properties` is open below its level: not checked further."""
    for part in parts:
        node = _deref(node)
        props = node.get("properties")
        if props is None:
            return True
        if part not in props:
            return False
        node = props[part]
    return True


SUBS = ("move", "script", "est", "certifying")  # frame.host's nullable objects (page.schema.json frame_host)


def _inner_reads(text: str) -> list[tuple[str, str]]:
    """(sub, key) for every read of frame.host's nullable objects in one page file: `host.script.name` chains, and the names a file
    binds to one (`const s = f.host.script;` then `s.elapsed`, read up to the end of its top-level function: a `}` at column 0).
    A block is the frame's host object: `host`, or a name bound to it."""
    blocks = "|".join(sorted({"host", *re.findall(r"\b(\w+)\s*=\s*(?:\w+\??\.)*host\s*[;,)]", text)}))
    subs = "|".join(SUBS)
    out = [(m.group(1), m.group(2)) for m in re.finditer(rf"\b(?:{blocks})\??\.({subs})\??\.([A-Za-z_]\w*)", text)]
    for m in re.finditer(rf"\b(\w+)\s*=\s*(?:\w+\??\.)*(?:{blocks})\??\.({subs})\s*[;,)]", text):
        end = text.find("\n}", m.end())
        scope = text[m.end() : len(text) if end < 0 else end]
        out += [(m.group(2), r.group(1)) for r in re.finditer(rf"\b{re.escape(m.group(1))}\??\.([A-Za-z_]\w*)", scope)]
    return out


def test_every_page_read_of_a_hello_or_frame_key_is_in_the_contract():
    """Every `hello.X` and `frame.host|sim` read in web/ names a key the contract has, or one of hwc/1's core keys (hwc.wire.check checks
    those). A read the schema does not name fails here; a producer rename then shows as a red schema test, not as a blank panel. The
    keys inside frame.host's move, script, est and certifying are read through aliases too (`_inner_reads`)."""
    hello_core = set(schemas.load("wire")["$defs"]["hello"]["properties"])
    missing: list[str] = []
    for path in sorted((ROOT / "web").rglob("*.js")):
        if "node_modules" in path.parts:
            continue
        text = path.read_text()
        for parts in _chains(READ_HELLO, text):
            if parts[0] not in hello_core and not _exists(SCHEMA["$defs"]["hello_ext"], parts):
                missing.append(f"{path.relative_to(ROOT)}: hello.{'.'.join(parts)}")
        for parts in _chains(READ_FRAME, text):
            if not _exists(SCHEMA["$defs"]["frame_ext"], parts):
                missing.append(f"{path.relative_to(ROOT)}: frame.{'.'.join(parts)}")
        for sub, key in _inner_reads(text):
            if not _exists(SCHEMA["$defs"]["frame_host"], [sub, key]):
                missing.append(f"{path.relative_to(ROOT)}: frame.host.{sub}.{key}")
    assert missing == [], "\n".join(missing)


# a `host.X` read in the control page: the frame's host block (`host` or a name bound to it: the instruments, the balls, the camera).
# DOM names that also go by `host` (a canvas's parent, a stage's host element) are not frame keys
DOM_HOST = {"addEventListener", "append", "left", "top"}
# frame host keys the page reads that no frame emits (a dead read: the page sees undefined): named here with the reason, never silently.
# Empty: the last one (host.cam, the camera panel) was removed (#188).
NO_PRODUCER: dict[str, str] = {}


def test_every_host_key_the_control_page_reads_is_in_the_frame_contract():
    """Every `host.X` read in web/control names a key the frame's host block has (page.schema.json frame_host). `host.rules` was read by
    the instruments and the balls since 4f292ee9 while no frame carried it: the page threw on every first frame (#179). The scan reads the
    whole page, so any alias of the frame's host object is checked, not only `f.host`."""
    props = SCHEMA["$defs"]["frame_host"]["properties"]
    missing: list[str] = []
    for path in sorted((ROOT / "web" / "control").rglob("*.js")):
        for m in re.finditer(r"\bhost\.([A-Za-z_]\w*)", path.read_text()):
            key = m.group(1)
            if key in props or key in DOM_HOST or key in NO_PRODUCER:
                continue
            missing.append(f"{path.relative_to(ROOT)}: host.{key}")
    assert missing == [], "\n".join(missing)


def test_the_stall_guard_fails_on_an_unchanging_state_however_many_frames_arrive():
    """The drive wait's guard: a state that stays the same for STALL_S fails, with the reason, while frames keep arriving."""
    now = [0.0]
    stall = Stall(clock=lambda: now[0])
    with pytest.raises(AssertionError, match="the drives did not come on"):
        for _ in range(10_000):  # (a stream of frames has no bearing: the key is the state)
            stall.tick("stopped", "the drives did not come on")
            now[0] += 1.0


def test_the_stall_guard_is_kept_by_a_state_that_keeps_changing():
    now = [0.0]
    stall = Stall(clock=lambda: now[0])
    for i in range(1_000):  # each step is a new state, so the guard is never reached
        stall.tick(f"state-{i}", "the drives did not come on")
        now[0] += 1.0
