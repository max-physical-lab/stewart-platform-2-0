"""The host -> page /ws contract: the simulated machine's hello and frame (the emulator served as the hub serves it:
host/served/reallive.py) pass hwc's contract (hwc.wire.check: hwc/1's required keys, against the robot JSON the rig reads as:
host/rules/robotjson.py); the consumer keys beside them (hello's extensions, frame's host and sim blocks) match host/schema/page.schema.json,
which is the one list of what the page reads; and every read path in web/ exists in that schema or in hwc/1's core. The page swallows
a missing field (`?? null`), so a rename here would otherwise pass every test and break the screen. Loads the simulator twice (the
twin, the emulator's plant): in the lane with n = 2."""

from host.session.policy import new_lease
import json
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from hwc import schemas, wire
from hwc.robot import validate_robot

from jsonschema import Draft202012Validator

from host.world import launch
from host.session import hostframe, machsel, modectx
from host.rules import robotjson
from host.contract.modereg import MODES
from host.rules.opening import Opening
from host.machine.silence import HostSilence
from host.session.policy import REAL_POLICY
from host.served import reallive
from tests import built
from tests.helpers import routine_cmd
from tests.realws import away
from tests.emufix import SCALE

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


def errors(definition: str, doc) -> list[str]:
    """Every violation of `doc` against one $defs entry of page.schema.json, as `json-path: message` lines (none: it passes)."""
    v = Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{definition}"})
    return [f"{e.json_path}: {e.message}" for e in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))]


@pytest.fixture(scope="module")
def session():
    """(hello, a frame with the simulated world, the live session, its frames' list, its lease)."""
    out: list = []
    lease = new_lease(REAL_POLICY)
    built.fresh_delivery()
    live = reallive.build(machsel.parse("emu"), Opening(SCALE, camera="emu", powered=True), out.append, lease)
    live.start()
    live.gate.watch(True)
    try:
        stall = Stall()
        while not any(
            m.get("type") == "frame" and "sim" in m for m in list(out)
        ):  # the emulator's first world report is in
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
    assert (
        [m["name"] for m in hello["modes"]] == list(MODES) and hello["mode"] in MODES and frame["mode"] == hello["mode"]
    )
    assert len(frame["base"]["pose"]) == 6 and frame["paused"] is False and frame["k"] == hello["k"]


def test_hello_extension_matches_the_schema(session):
    hello, _ = session[:2]
    assert errors("hello_ext", hello) == []
    assert "sim" in hello, "the emulated machine's hello carries hello.sim"
    assert hello["level"] == modectx.level_said()  # (what `status.level` shows: the one Balance adds)


def test_frame_extension_matches_the_schema(session):
    _, frame = session[:2]
    assert errors("frame_ext", frame) == []
    assert frame["type"] == "frame"


def _move_home(live, out) -> None:
    """The plate at home by a Move of its own, and landed."""
    assert live.command({"type": "move", "target": list(live.session.ready()[0].home), "speed": 1.0}, 7) is True
    stall = Stall()
    while away(live.session) is not None or live.started_by is not None:
        stall.tick(len(out), "the plate did not reach home")
        time.sleep(0.05)


def _check_planned(out) -> None:
    """The Go's reply as the Move card's line and the client read it."""
    planned = next(m for m in out if m.get("type") == "planned")
    assert planned["T"] >= planned["Tmin"] >= 0 and (planned["binding"] is None or "kind" in planned["binding"])


def test_a_running_script_frame_matches_the_schema(session):
    """A script run through the emulated session (its frames say frame.host.script while it runs): every frame that comes meanwhile
    validates, one of them with script non-null, then the run is stopped. The Go's move and the certifying keys have no run here; their
    shapes are checked by the schema's own properties (and the static scan below)."""
    _, _, live, out, lease = session
    lease.take(7, {"type": "claim"})
    since = len(out)
    assert live.command({"type": "power", "action": "enable"}, 7) is True  # a script runs on enabled drives
    stall = Stall()
    while (
        state := live.session.machine.status().state
    ) != "on":  # the live machine starts cold: Enable is answered before the drives are on
        stall.tick(
            state, f"the drives did not come on (stuck at {state!r}; hold: {live.session.machine.hold_enable!r})"
        )  # keyed on the state: frames keep arriving whether or not the drives come on
        time.sleep(0.05)
    _move_home(live, out)
    _check_planned(out)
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


def test_every_silence_the_frame_can_carry_matches_the_schema():
    """host.power's `quiet` and `why` as hostframe.silence_fields writes them, the not-measured case included (no current HEALTH: `quiet` null,
    c32427b54); a schema that types `quiet` as boolean only failed every daemon frame with no HEALTH yet (#1511)."""
    power = "#/$defs/frame_host/properties/power/properties"
    for silence in (None, hostframe.NO_SILENCE, HostSilence(True, 3, 0.25, "held")):
        fields = hostframe.silence_fields(silence)
        for key, value in fields.items():
            v = Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": f"{power}/{key}"})
            assert [e.message for e in v.iter_errors(value)] == [], (silence, key, value)


def test_the_pages_word_defaults_hold_no_copy_of_the_host():
    """web/control/hostwords.js: before hello (setWords) the host's number is null, so a word shows '–', and its power words are none.
    The values hello sends are pinned by test_hello_extension_matches_the_schema (f5Hz, powerWords)."""
    from hwc.serve import WEB  # hostwords lives in hwc now (hwc/control/hostwords.js)

    js = f"import({str(WEB / 'control/hostwords.js').__repr__()}).then(({{ words }}) => console.log(JSON.stringify(words)))"
    out = subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == {"f5Hz": None, "power": {}}


def test_the_pages_enumerations_are_the_hosts(session):
    """The control page's modes are hello.modes (plan.js modeNames: no copy of them); its throw-spec keys are launch.LAUNCH_MODES."""
    hello, _ = session[:2]
    js = (
        "Promise.all([import('./web/control/plan.js'), import('./web/control/catch/throwspec.js')])"
        ".then(([a, b]) => { const hello = JSON.parse(process.argv[1]); console.log(JSON.stringify({ modes: a.modeNames(hello), by: b.BY })); })"
    )
    from hwc.serve import WEB  # plan.js imports hwc/control/*: the resolver hook maps them (hwc/web/node-resolve.mjs)

    out = subprocess.run(
        ["node", "--import", str(WEB / "node-resolve.mjs"), "-e", js, json.dumps({"modes": hello["modes"]})],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    page = json.loads(out)
    assert page["modes"] == list(MODES)
    assert set(page["by"]) == set(launch.LAUNCH_MODES) | {"rest"}


# ---- the static scan: every read of the page's hello and frame keys exists in the contract ----


def _deref(doc: dict, node: dict) -> dict:
    while "$ref" in node:
        node = doc["$defs"][node["$ref"].rsplit("/", 1)[1]]
    return node


# the language's own members, which a page may read off a value that names no keys (a new one fails until it is listed)
MEMBERS = {
    "array": {
        "at",
        "every",
        "filter",
        "find",
        "forEach",
        "includes",
        "indexOf",
        "join",
        "length",
        "map",
        "reduce",
        "slice",
        "some",
    },
    "string": {
        "at",
        "includes",
        "indexOf",
        "length",
        "replace",
        "slice",
        "split",
        "startsWith",
        "toLowerCase",
        "toUpperCase",
    },
}


def _exists(doc: dict, node: dict, parts: list[str]) -> bool:
    """True when `doc` names the path `parts` below `node`. A node that does not name its keys (`properties`, or `additionalProperties` for a
    map) names nothing below it, so a read there fails (#825); an array or string has only its built-in members, at the end of a path."""
    for i, part in enumerate(parts):
        node = _deref(doc, node)
        types = node.get("type", [])
        types = [types] if isinstance(types, str) else types
        if part in node.get("properties", {}):
            node = node["properties"][part]
        elif isinstance(node.get("additionalProperties"), dict):
            node = node["additionalProperties"]
        elif part.isdigit() and "items" in node:
            node = node["items"]
        else:
            return i == len(parts) - 1 and any(part in MEMBERS.get(t, ()) for t in types)
    return True


# a name `host` that is a DOM element (a canvas's parent, a stage's host element), not the frame's block
DOM_HOST = {"addEventListener", "append", "left", "top"}


def _named(path: str) -> bool:
    """True when the contract names the place `path` (hello.…, host.… or sim.…) a page reads."""
    head, *rest = path.split(".")
    if head == "hello":
        wire = schemas.load("wire")
        return (
            not rest
            or _exists(SCHEMA, SCHEMA["$defs"]["hello_ext"], rest)
            or _exists(wire, wire["$defs"]["hello"], rest)
        )
    return (head == "host" and bool(rest) and rest[0] in DOM_HOST) or _exists(
        SCHEMA, SCHEMA["$defs"]["frame_ext"], [head, *rest]
    )


@pytest.fixture(scope="module")
def page_reads() -> list[tuple[str, list[str]]]:
    """(file, the places it may read) for every read in web/, aliases and arguments followed (tests/page_reads.mjs)."""
    from hwc.serve import WEB

    env = {**os.environ, "HWC_WEB": str(WEB)}
    out = subprocess.run(
        ["node", "tests/page_reads.mjs"], cwd=ROOT, capture_output=True, text=True, check=True, env=env
    ).stdout
    return [(r["file"], r["paths"]) for r in json.loads(out)]


def test_every_page_read_of_a_hello_or_frame_key_is_in_the_contract(page_reads):
    """A read the schema does not name fails here (hwc/1's core keys are hwc.wire.check's); a producer rename then shows as a red schema test,
    not as a blank panel. The page swallows a missing key, and `host.rules` threw on every first frame (#179)."""
    missing = sorted({f"{file}: {' | '.join(paths)}" for file, paths in page_reads if not any(map(_named, paths))})
    assert missing == [], "\n".join(missing)


@pytest.mark.parametrize(
    ("file", "path"),
    [
        (
            "hwc/control/power.js",
            "host.power.fault",
        ),  # web/control/page.js hands the frame to the card, which binds its power block (#811)
        ("hwc/control/power.js", "host.power.motor"),  # and on to the motor switch's own function
        ("hwc/control/scriptcard.js", "host.script.elapsed"),  # a name bound to a nullable block
    ],
)
def test_the_scan_follows_an_alias_across_bindings_and_calls(page_reads, file, path):
    """A scan that resolves nothing would pass the contract test with nothing checked."""
    assert any(f == file and path in paths for f, paths in page_reads), path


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


@pytest.mark.parametrize(
    ("path", "named"),
    [
        ("sim.ball.pos", True),
        ("host.power.drives.map", True),  # an array's own member
        ("sim.ball.nonexistent", False),  # below a block that once named no keys (#825)
        ("host.stream.nonexistent", False),  # and below one that still names none
        ("host.power.drives.nonexistent", False),
        ("hello.judge.nonexistent", False),
        ("hello.sim.launch.height.nonexistent", False),
    ],
)
def test_a_read_below_a_block_that_does_not_name_it_is_not_in_the_contract(path, named):
    assert _named(path) is named
