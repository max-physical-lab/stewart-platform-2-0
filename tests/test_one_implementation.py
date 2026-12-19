"""One implementation per concept: each shared constant and each role has exactly one defining module.
AST scans of the production packages (tests excluded); no line numbers, so edits do not drift it. Each file's facts come from one walk,
cached by its content (tests/scanfacts.py: the scans ran at collection, 10-14 s of lint's rules stage, 12-14). Each case asserts
exactly one definition, at its owner. A name that still has a second copy is a strict xfail stating that copy: once the
copy is removed the case XPASSes, and its marker comes off here."""

from __future__ import annotations

import ast
import functools
from pathlib import Path
from typing import Any

import pytest

from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = (
    "*.py",
)  # the AST scan reads every production module: any Python change can move a definition (source/affected.py)
PKGS = (
    "core",
    "kin",
    "hw",
    "host",
    "plant",
    "control",
    "evals",
    "space",
    "twin",
    "ident",
    "bench",
    "vision",
    "mech",
    "tools",
)


CODE_TEXTS = ("sp2.tape/1",)  # the code strings `_files_with` may ask about: each is a fact of every file
CALLED = ("drive", "start_run")  # the attribute calls `_calls` may ask about


def _callee(f: ast.expr) -> str | None:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None


def _module_level_names(tree: ast.Module) -> list[str]:
    """What the file defines at module level (assignment, tuple target, def or class)."""
    out: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out.add(node.name)
        targets = (
            node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        out |= {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
    return sorted(out)


def _num_check(tree: ast.Module) -> bool:
    """A module-level `_num` that calls is_number (a JSON-number check with a range). The name `_num` alone is not the role: camd_http's
    `_num` reads a query-string value with a default and calls no check."""
    return any(
        isinstance(n, ast.FunctionDef)
        and n.name == "_num"
        and any(
            isinstance(c, ast.Call) and getattr(c.func, "id", getattr(c.func, "attr", None)) == "is_number"
            for c in ast.walk(n)
        )
        for n in tree.body
    )


def _run_names(tree: ast.Module) -> set[str]:
    """The names hwc.run is bound to: `from hwc import run [as …]`, `import hwc.run as …`."""
    names: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "hwc":
            names |= {a.asname or a.name for a in n.names if a.name == "run"}
        elif isinstance(n, ast.Import):
            names |= {a.asname for a in n.names if a.name == "hwc.run" and a.asname}
    return names


def _run_writer(tree: ast.Module) -> bool:
    """A call of hwc.run's writers (make, write, write_index) through a name `_run_names` binds."""
    names = _run_names(tree)
    return any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr in {"make", "write", "write_index"}
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id in names
        for n in ast.walk(tree)
    )


def _code_strings(tree: ast.Module) -> list[str]:
    """Every string constant except docstrings and other bare expression statements (a mention is not code)."""
    bare = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in bare
    ]


def _opens_serial(tree: ast.Module) -> bool:
    """serial.Serial(...) or serial_for_url(...) (host/link/linkio.py is the one owner)."""
    return any(
        isinstance(n, ast.Call)
        and (
            (isinstance(n.func, ast.Attribute) and n.func.attr == "Serial")
            or (isinstance(n.func, ast.Name) and n.func.id == "serial_for_url")
        )
        for n in ast.walk(tree)
    )


def _inline_wrap(tree: ast.Module) -> bool:
    """arctan2(sin(x), cos(x)) with one x (np.* or math.*, any module prefix)."""
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Call) and _callee(n.func) in {"arctan2", "atan2"} and len(n.args) == 2
        ):  # np.arctan2 and math.atan2
            s, c = n.args
            if (
                isinstance(s, ast.Call)
                and isinstance(c, ast.Call)
                and _callee(s.func) == "sin"
                and _callee(c.func) == "cos"
                and len(s.args) == 1
                and len(c.args) == 1
                and ast.dump(s.args[0]) == ast.dump(c.args[0])
            ):
                return True
    return False


def _mode_values(tree: ast.Module) -> list[str | None]:
    """What the file assigns to a host's `mode` (`host.mode`, `s.host.mode`, `h.mode`; the Host's own `self.mode` is not one): the callee of
    each value that is a call, else None."""
    out: list[str | None] = []
    for n in (x for x in ast.walk(tree) if isinstance(x, ast.Assign)):
        for t in n.targets:
            pairs = (
                list(
                    zip(
                        t.elts,
                        n.value.elts if isinstance(n.value, ast.Tuple) else [n.value] * len(t.elts),
                        strict=False,
                    )
                )  # (a starred target takes several)
                if isinstance(t, ast.Tuple)
                else [(t, n.value)]
            )
            out += [
                _callee(value.func) if isinstance(value, ast.Call) else None
                for target, value in pairs
                if isinstance(target, ast.Attribute)
                and target.attr == "mode"
                and _callee(target.value) in ("host", "h")
            ]
    return out


def _file_facts(rel: str, tree: ast.Module) -> dict[str, Any]:
    """Everything the rules below ask of one production file, from its text alone (tests/scanfacts.py caches it by the file's content)."""
    strings = _code_strings(tree)
    return {
        "names": _module_level_names(tree),
        "num_check": _num_check(tree),
        "run_writer": _run_writer(tree),
        "texts": [t for t in CODE_TEXTS if any(t in s for s in strings)],
        "serial": _opens_serial(tree),
        "inline_wrap": _inline_wrap(tree),
        "power": any(isinstance(n, ast.FunctionDef) and n.name == "power" for n in tree.body),
        "modes": _mode_values(tree),
        "calls": sorted(
            {
                n.func.attr
                for n in ast.walk(tree)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in CALLED
            }
        ),
    }


RULE_DATA = (  # what only the rules read: an edit to these keeps the cached facts
    "SELECTED_BY",
    "PKGS",
    "OWNERS",
    "LATER",
    "GONE_REEXPORTS",
    "ROLE_XFAIL",
    "WRAP_COPIES",
    "RODRIGUES_COPIES",
    "ROLES",
    "INLINE_WRAP_KERNELS",
    "MOTION_INSTALLS",
    "DRIVERS",
    "ENGINE_STARTS",
    "STOPS",
    "SIMULATED",
)


@functools.cache
def _facts() -> dict[str, dict[str, Any]]:
    """rel -> _file_facts of every production module."""
    files = [p.relative_to(ROOT).as_posix() for pkg in PKGS for p in sorted((ROOT / pkg).rglob("*.py"))]
    return scan(__file__, files, _file_facts, data=RULE_DATA)


@functools.cache
def _module_names() -> dict[str, frozenset[str]]:
    """name -> the production files that define it at module level."""
    out: dict[str, set[str]] = {}
    for rel, facts in _facts().items():
        for name in facts["names"]:
            out.setdefault(name, set()).add(rel)
    return {k: frozenset(v) for k, v in out.items()}


def _defs(*names: str) -> set[str]:
    return set().union(*(_module_names().get(n, frozenset()) for n in names))


def _having(fact: str) -> set[str]:
    return {rel for rel, facts in _facts().items() if facts[fact]}


def _json_number_checks() -> set[str]:
    """Files that define is_number, or a module-level `_num` that calls it (`_num_check`)."""
    return _defs("is_number") | _having("num_check")


def _files_with(text: str) -> set[str]:
    assert text in CODE_TEXTS, f"{text!r}: add it to CODE_TEXTS (each is a fact of every file)"
    return {rel for rel, facts in _facts().items() if text in facts["texts"]}


def _range_tables() -> set[str]:
    """Files of the control page that define a throw/aim range table (one spec, owned by the host)."""
    return {
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "web" / "control").rglob("*.js")
        if "RANGE = {" in p.read_text() or "ENVELOPES = {" in p.read_text()
    }


# Constants: name -> the one module that defines it (None: the name must not be defined in production at all).
OWNERS: dict[str, str | None] = {
    "ASSETS": "core/paths.py",
    "RATE": None,
    "RATE_INT": "host/machine/timing.py",
    "CAN_BIT_RATE": "hw/can.py",
    "TICK": None,
    "DRIVE_TICK": "hw/drive.py",
    "CLOCK_CHUNK_S": None,
    "NONE_TEXT": None,
    "BUILTINS": None,
    "SAMPLE_HZ": None,
    "J_B_DOC": None,
    "J_COIN_DOC": None,
    "ASSUMED_D": None,  # unused, deleted
    "REPLAY_DT": "host/tapes/tape.py",
    "SOLVER_DT": "host/world/launch.py",
    "BOARD_DT": "host/calrun/boardrun.py",
    "ZERO": "kin/crank.py",
    "HOME": "host/cal/calibrate.py",
    "HOME_TIMEOUT_S": "host/session/simulate.py",
    "AT_ZERO": "host/session/scenarios.py",
    "PEAK": "host/calrun/boardrun.py",
    "DEFAULT_MOVE_PEAK": None,  # gone: a move's speed is a share of MOVE_PEAK_MAX (host/base/rigdata.py MOVE_SPEED)
    "HOLD_ERR": "host/base/rigdata.py",
    "RAMP_ERR": "host/base/rigdata.py",
    "TH_MIN": "host/base/rigdata.py",  # crankrig dissolved (ec92f4e7, eb9d3f79)
    "TH_MAX": "host/base/rigdata.py",
    "MOVE_PEAK_MAX": "host/base/rigdata.py",
    "RUN_PEAK": "host/base/rigdata.py",
    "TRIM_PEAK": "host/base/rigdata.py",
    "TRAJ_TH_MAX": "host/base/rigdata.py",
    "EASE": "host/base/rigdata.py",
    "READ_HZ": None,
    "MIN_PEAK": "host/tapes/tapestat.py",
    "CERTIFY_S": "host/session/policy.py",
    "WAY_OUT_S": None,  # a way out was the sim session's (retired with the sim kind)
    "DEG": "core/angle.py",
    "G_M": "core/units.py",
    "G_MM": "core/units.py",
    "COUNT_DEG": "host/tapes/tapestat.py",
    "FINE_STEP": "host/tapes/tapestat.py",
    "ENABLE_TIMEOUT": "host/base/rigdata.py",
    "TRAJ_START_TOL": "host/base/rigdata.py",
    "TRAJ_DT": "host/base/rigdata.py",
    "TRAJ_MIN_N": "host/base/rigdata.py",
    "FIRST_SCALE": "host/safety/ladder.py",
    "MM": "core/units.py",
    "FW_TICK": "host/machine/machine.py",
    "REPLY_TIMEOUT": "host/base/linkvocab.py",
    "QOK_ALL": "host/base/fwcfg.py",
    "HOME_TOL": "host/base/rigdata.py",
    "AT_HOME_DEG": None,  # retired (#854): calrecord reads HOME_TOL, the one home tolerance
    "TURN": "host/link/calmodel.py",  # one crank turn, rad; wiring, zerocheck and the rest import it
    "TURN_DEG": "host/link/calmodel.py",  # the same turn in degrees (#854: wiring and zerocheck had their own copies)
    "REST": "host/safety/powerrules.py",  # rad/s of crank at rest (the firmware's); one meaning per name (#854)
    "REST_HOLD_S": "host/machine/timing.py",  # s held at rest after the boot (was timing.REST)
    "SAME_POSE_RAD": "host/served/realturn.py",  # rad: reads this close are the same pose (was realturn.REST)
    "CALIB_VERSION": "host/link/calmodel.py",
    "RECORD_NAME": "core/paths.py",
    "FW_G474": "core/paths.py",
    "REPLY_LATE": "hw/drive.py",
    "PLATFORM": "host/base/rigdata.py",
    "CRANK": "host/base/rigdata.py",
    "ACTIONS": "host/base/linkvocab.py",
}
# names that still have a second copy: the strict xfail states the copy (it fails once the copy is gone).
LATER: dict[str, str] = {}


def _constant_cases():
    for name, owner in OWNERS.items():
        marks = [pytest.mark.xfail(strict=True, reason=LATER[name])] if name in LATER else []
        yield pytest.param(name, owner, marks=marks, id=name)


@pytest.mark.parametrize(("name", "owner"), list(_constant_cases()))
def test_constant_has_one_definition(name: str, owner: str | None) -> None:
    got = _defs(name)
    assert got == ({owner} if owner else set()), f"{name}: defined in {sorted(got)}"


# Re-exports nobody imports: a module that imports a name only to pass it on. Each name must not be bound by a module-level
# import there; its one owner is the module that defines it, and a user imports it from there.
GONE_REEXPORTS: dict[str, frozenset[str]] = {
    "host/calrun/boardcal.py": frozenset({"MIN_IDS", "STILL_DEG", "STILL_PX", "STILL_S"}),
    "host/machine/realmachine.py": frozenset({"CONNECT_TIMEOUT", "RECONNECT", "RUNNING"}),
    "evals/scenarios.py": frozenset({"DROP", "DROP_V"}),
    "twin/proxies.py": frozenset({"pieces_fatness"}),
}


@pytest.mark.parametrize(("rel", "name"), [(r, n) for r, names in GONE_REEXPORTS.items() for n in sorted(names)])
def test_reexport_is_gone(rel: str, name: str) -> None:
    tree = ast.parse((ROOT / rel).read_text(), rel)
    bound = {a.asname or a.name for node in tree.body if isinstance(node, ast.ImportFrom) for a in node.names}
    assert name not in bound, f"{rel} re-exports {name}, which no module imports from it"


# Roles: (concept, defining files, the one owner); the case fails when a second module defines the concept.
# Roles whose second copy still exists: the strict xfail states that copy (it fails once the copy is gone).
ROLE_XFAIL: dict[str, str] = {}
# Copies of the angle wrap and of the Rodrigues rotation outside their owners (core/angle.py, core/rot.py). Each allowed copy states why it
# cannot call the owner: the numba kernels are @njit and core/angle.py, core/rot.py are plain Python.
WRAP_COPIES: dict[str, str] = {
    "space/ik.py": "numba kernel: the atan2(sin, cos) wrap inline (@njit), cannot call core.angle.wrap",
    "space/nbclear.py": "numba kernel: the floor form q - 2π·floor((q+π)/2π), not atan2; cannot call core.angle.wrap",
    "kin/crankkernel.py": "numba kernel: atan2 of the two parts (@njit), cannot call core.angle.wrap",
}
RODRIGUES_COPIES: dict[str, str] = {
    "space/ik.py": "numba kernel: rot_into writes the rotation into R in place (@njit), cannot call core.rot.rot"
}
ROLES: list[tuple[str, set[str], set[str], str]] = [
    (
        "calibration: calib.save is retired (calstore.update writes)",
        _defs("save") & {"host/cal/calib.py"},
        set(),
        "calib-writer",
    ),
    ("serial port: one opener (host/link/linkio.py)", _having("serial"), {"host/link/linkio.py"}, "serial-opener"),
    ("motion: min-jerk is one curve", _defs("min_jerk", "minjerk", "min_jerk_u"), {"core/profile.py"}, "min-jerk"),
    ("motion: smoothstep is one curve", _defs("smoothstep"), {"core/profile.py"}, "smoothstep"),
    (
        "geometry: one Rodrigues",
        _defs("rot", "rotvec", "rodrigues", "rot_vec", "_rot", "_turn", "rot_into"),
        {"core/rot.py", *RODRIGUES_COPIES},
        "rodrigues",
    ),
    ("geometry: one angle wrap", _defs("wrap", "_wrap", "wrap_deg"), {"core/angle.py", *WRAP_COPIES}, "wrap"),
    ("message: one JSON-number check", _json_number_checks(), {"host/base/refused.py"}, "is-number"),
    ("refusal: one class", _defs("Refused"), {"host/base/refused.py"}, "refused"),
    ("stream: one filter", _defs("StreamFilter"), {"host/rules/setpoint.py"}, "stream-filter"),
    ("move: one planner", _defs("plan_move", "start_ramp"), {"host/rules/planning.py"}, "move-planner"),
    (
        "script: one runner",
        {f for f in _defs("ScriptRun", "Run") if f.startswith("host/")},
        {"host/session/scriptrun.py"},
        "script-runner",
    ),
    ("rig map: one", _defs("to_crank", "to_target", "th_q", "theta_of"), {"host/rules/rigmap.py"}, "rig-map"),
    (
        "engine: one controller (Host); allowed: the crank-level Engine, for benches without a top plate",
        _defs("Host", "Engine"),
        {"host/session/host.py", "host/cranklevel/rigengine.py"},
        "one-engine",
    ),
    ("record: sp2.tape/1 is written in one place", _files_with("sp2.tape/1"), {"host/tapes/tape.py"}, "tape-format"),
    (
        "record: hwc.run/1 is built and written in one place",
        _having("run_writer"),
        {"host/served/tape_export.py"},
        "run-format",
    ),
    ("FK: CrankIK is one class", _defs("CrankIK"), {"kin/crank.py"}, "crankik"),
    ("FK: pose_rotation is one function", _defs("pose_rotation"), {"kin/crank.py"}, "pose-rotation"),
    (
        "pose: one Rz·Ry·Rx forward and one inverse (the kernels)",
        _defs("rpy_matrix", "euler_rpy"),
        {"kin/crankkernel.py"},
        "rpy-convention",
    ),
    (
        "drive: the acceleration ceiling has one reference (hw/servo.py) and one numba mirror (plant/kernel.py)",
        _defs("ceiling"),
        {"hw/servo.py", "plant/kernel.py"},
        "drive-ceiling",
    ),
    ("page: the throw range table is host-owned", _range_tables(), set(), "page-ranges"),
]


def _role_cases():
    for concept, got, owner, pid in ROLES:
        marks = [pytest.mark.xfail(strict=True, reason=ROLE_XFAIL[pid])] if pid in ROLE_XFAIL else []
        yield pytest.param(concept, got, owner, marks=marks, id=pid)


@pytest.mark.parametrize(("concept", "got", "owner"), list(_role_cases()))
def test_role_has_one_owner(concept: str, got: set[str], owner: set[str]) -> None:
    assert got == owner, f"{concept}: found in {sorted(got)}"


# The inline angle wrap atan2(sin(x), cos(x)) with one x: core/angle.py wrap is its one owner. A numba kernel cannot call it (wrap is
# plain Python), so each kernel that writes the form keeps its own, allow-listed here with the reason.
INLINE_WRAP_KERNELS: dict[str, str] = {
    "space/ik.py": "numba kernel (@njit inline): cannot call core.angle.wrap, a plain-Python function"
}


def _inline_wraps() -> set[str]:
    """Files outside core/angle.py that write the inline wrap (`_inline_wrap`)."""
    return _having("inline_wrap") - {"core/angle.py"}


def test_the_angle_wrap_is_inline_only_in_the_allow_listed_kernels() -> None:
    """core/angle.py wrap is the one owner; a new inline copy fails here, and so does an allow-list entry whose copy is gone."""
    assert _inline_wraps() == set(INLINE_WRAP_KERNELS), f"inline wraps: {sorted(_inline_wraps())}"


def test_the_recorded_run_classes_name_what_they_hold():
    """The served recording (host/served/realrecord.py ServedRecording) and the tape read back (host/tapes/tape.py TapeFile) are not both `Recording`."""
    assert _defs("Recording") == set()


def test_the_crankrig_package_is_gone_its_modules_are_the_one_stack():
    """host/crankrig is gone; its parts are the one stack's modules."""
    assert not (ROOT / "host" / "crankrig").exists()
    for f in (
        "cranklevel/rigengine",
        "rules/admit",
        "session/scriptrun",
        "safety/recover",
        "cranklevel/rigverbs",
        "base/refused",
        "rules/rigmap",
        "base/rigdata",
    ):
        assert (ROOT / "host" / f"{f}.py").exists(), f


def test_the_ladder_is_one_module():
    assert _defs("begin", "step") and all(p.startswith("host/safety/recover.py") for p in _defs("qok"))


def test_one_power_handler():
    """The verb table's power dispatches to one module-level function (host/session/powerverb.py); the machines' own methods named power are
    the machine interface, not the verb."""
    found = {rel for rel in _having("power") if rel.startswith("host/")}
    assert found == {"host/session/powerverb.py"}, found


# Pose control enters three ways only (CLAUDE.md 鐵律 10): real time (stream, balance), move (move, park), script (a compiled trajectory).
# A new way to move the machine is a new verb of one of the three, installed here; never a script or a job writing the host's mode itself.
MOTION_INSTALLS = {
    "host/served/reallive.py": "Live.drive: stream, move, park, script",
    "host/served/realmodes.py": "the balance trial",
}
DRIVERS = {
    "host/session/streamverb.py",
    "host/served/realmove.py",
    "host/served/realscripts.py",
}  # the callers of Live.drive: the three kinds
ENGINE_STARTS = {
    "host/cranklevel/rigverbs.py",
    "host/calrun/boardrec.py",
}  # the crank-level rig's engine: its verbs, and its board record
STOPS = {
    "host/served/realhold.py",
    "host/served/realrun.py",
    "host/served/rtrun.py",  # _abandon (#1199, #1416): a refused MOTION or trajectory installs Hold(measured, "idle") only, as realrun._board_hold
    "host/served/realsensor.py",  # poll_sensor (A2): a camera fault installs stop_mode only
    "host/served/realsession.py",
    "host/served/realwall.py",
}  # a Hold or a brake only
SIMULATED = {
    "bench/simreplay.py",
    "evals/validate.py",
    "host/session/simulate.py",
    "host/session/simtrial.py",
    "host/session/delivery.py",
    "host/tools/busload.py",
    "ident/sim.py",
    "ident/step_can.py",
}


def _mode_installs() -> dict[str, list[str | None]]:
    """file -> what it assigns to a host's `mode` (`_mode_values`)."""
    return {rel: facts["modes"] for rel, facts in _facts().items() if facts["modes"]}


def _calls(attr: str) -> set[str]:
    assert attr in CALLED, f"{attr!r}: add it to CALLED (each is a fact of every file)"
    return {rel for rel, facts in _facts().items() if attr in facts["calls"]}


CAMD_CONTROL_OWNERS = {
    "host/calrun/boardrec.py",  # camd_post/camd_control: the one path that posts camd control (#1212)
    "vision/camd_http.py",  # camd's own HTTP face (the routes being posted to)
}


def test_camd_control_is_posted_only_by_boardrec():
    """#1212: no production module posts camd's control routes (record/stop/profile) itself --
    control goes through the hub (host/served/realcmd.py camd_verb over boardrec.camd_control);
    camd reads (GET /status, /detections, /snap) stay direct and are not this rule."""
    bad = []
    for pkg in PKGS:
        for path in sorted((ROOT / pkg).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel in CAMD_CONTROL_OWNERS:
                continue
            text = path.read_text()
            if '"/record' in text or "'/record" in text or '"/profile?' in text or "'/profile?" in text:
                bad.append(rel)
    assert not bad, bad


def test_pose_control_enters_only_by_stream_balance_move_and_script():
    found = _mode_installs()
    assert set(found) == set(MOTION_INSTALLS) | STOPS | SIMULATED, sorted(found)
    for rel in STOPS:
        assert set(found[rel]) <= {"Hold", "stop_mode"}, f"{rel}: a stop installs a motion"
    assert _calls("drive") == DRIVERS, sorted(_calls("drive"))
    assert _calls("start_run") == ENGINE_STARTS, sorted(_calls("start_run"))
