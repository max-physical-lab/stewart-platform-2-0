"""One implementation per concept: each shared constant and each role has exactly one defining module.
AST scans of the production packages (tests excluded); no line numbers, so edits do not drift it. Each case asserts
exactly one definition, at its owner. A name that still has a second copy is a strict xfail stating that copy: once the
copy is removed the case XPASSes, and its marker comes off here."""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # the AST scan reads every production module: any Python change can move a definition (source/affected.py)
PKGS = ("core", "kin", "host", "plant", "control", "evals", "space", "twin", "ident", "bench", "vision", "mech", "tools")


@functools.cache
def _trees() -> dict[str, ast.Module]:
    return {p.relative_to(ROOT).as_posix(): ast.parse(p.read_text(), str(p))
            for pkg in PKGS for p in sorted((ROOT / pkg).rglob("*.py"))}


@functools.cache
def _module_names() -> dict[str, frozenset[str]]:
    """name -> the production files that define it at module level (assignment, tuple target, def or class)."""
    out: dict[str, set[str]] = {}
    for rel, tree in _trees().items():
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                out.setdefault(node.name, set()).add(rel)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        out.setdefault(n.id, set()).add(rel)
    return {k: frozenset(v) for k, v in out.items()}


def _defs(*names: str) -> set[str]:
    return set().union(*(_module_names().get(n, frozenset()) for n in names))


def _run_writers() -> set[str]:
    """Files that call hwc.run's writers (make, write, write_index), reached through `from hwc import run` or `import hwc.run as …`."""
    out = set()
    for rel, tree in _trees().items():
        names: set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module == "hwc":
                names |= {a.asname or a.name for a in n.names if a.name == "run"}
            elif isinstance(n, ast.Import):
                names |= {a.asname for a in n.names if a.name == "hwc.run" and a.asname}
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in {"make", "write", "write_index"}
                    and isinstance(n.func.value, ast.Name) and n.func.value.id in names):
                out.add(rel)
    return out


def _code_strings(tree: ast.Module) -> list[str]:
    """Every string constant except docstrings and other bare expression statements (a mention is not code)."""
    bare = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in bare]


def _files_with(text: str) -> set[str]:
    return {rel for rel, tree in _trees().items() if any(text in s for s in _code_strings(tree))}


def _opened_serial() -> set[str]:
    """Files that open a serial port: serial.Serial(...) or serial_for_url(...) (host/link/linkio.py is the one owner)."""
    out = set()
    for rel, tree in _trees().items():
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                f = n.func
                if (isinstance(f, ast.Attribute) and f.attr == "Serial") or (isinstance(f, ast.Name) and f.id == "serial_for_url"):
                    out.add(rel)
    return out


def _range_tables() -> set[str]:
    """Files of the control page that define a throw/aim range table (one spec, owned by the host)."""
    return {p.relative_to(ROOT).as_posix() for p in (ROOT / "web" / "control").rglob("*.js")
            if "RANGE = {" in p.read_text() or "ENVELOPES = {" in p.read_text()}


# Constants: name -> the one module that defines it (None: the name must not be defined in production at all).
OWNERS: dict[str, str | None] = {
    "ASSETS": "core/paths.py", "RATE": "host/rate.py", "RATE_INT": "host/delivery.py", "CAN_BIT_RATE": "plant/can.py",
    "TICK": None, "DRIVE_TICK": "plant/drive.py", "CLOCK_CHUNK_S": None,
    "HZ": "host/cranklevel/rigengine.py", "FEED_HZ": "host/shadow/feed.py",
    "REPLAY_DT": "host/tapes/tape.py", "SOLVER_DT": "host/launch.py", "BOARD_DT": "host/cal/boardrun.py",
    "ZERO": "kin/crank.py", "HOME": "host/cal/calibrate.py", "HOME_TIMEOUT_S": "host/simulate.py", "AT_ZERO": "host/scripts.py",
    "PEAK": "host/cal/boardrun.py", "DEFAULT_MOVE_PEAK": None,  # gone: a move's speed is a share of MOVE_PEAK_MAX (host/cranklevel/rigdata.py MOVE_SPEED)
    "HOLD_ERR": "host/cranklevel/rigdata.py", "RAMP_ERR": "host/cranklevel/rigdata.py", "TH_MIN": "host/cranklevel/rigdata.py",  # crankrig dissolved (ec92f4e7, eb9d3f79)
    "TH_MAX": "host/cranklevel/rigdata.py", "MOVE_PEAK_MAX": "host/cranklevel/rigdata.py", "RUN_PEAK": "host/cranklevel/rigdata.py",
    "TRIM_PEAK": "host/cranklevel/rigdata.py", "TRAJ_TH_MAX": "host/cranklevel/rigdata.py",
    "EASE": "host/cranklevel/rigdata.py", "READ_HZ": None,
    "MIN_PEAK": "host/tapes/tapestat.py", "CERTIFY_S": "host/policy.py",
    "WAY_OUT_S": None,  # a way out was the sim session's (retired with the sim kind)
    "DEG": "core/angle.py", "G_M": "core/units.py", "G_MM": "core/units.py", "COUNT_DEG": "host/tapes/tapestat.py", "FINE_STEP": "host/tapes/tapestat.py",
    "ENABLE_TIMEOUT": "host/cranklevel/rigdata.py", "TRAJ_START_TOL": "host/cranklevel/rigdata.py", "TRAJ_DT": "host/cranklevel/rigdata.py", "TRAJ_MIN_N": "host/cranklevel/rigdata.py",
    "FIRST_SCALE": "host/safety/ladder.py", "RUNG": "host/safety/ladder.py",
}
# names that still have a second copy: the strict xfail states the copy (it fails once the copy is gone).
LATER: dict[str, str] = {
    "RATE": "host/delivery.py RATE and plant/can.py RATE are two meanings of one name",
    "RATE_INT": "host/delivery.py defines RATE; the owner's name is RATE_INT, importers included",
    "CAN_BIT_RATE": "plant/can.py defines RATE; the owner's name is CAN_BIT_RATE",
    "TICK": "plant/drive.py defines TICK; the owner's name is DRIVE_TICK (the firmware tick is fw_cfg.h FW_TICK, read by host/machine.py)",
    "DRIVE_TICK": "plant/drive.py defines TICK; the owner's name is DRIVE_TICK",
}


def _constant_cases():
    for name, owner in OWNERS.items():
        marks = [pytest.mark.xfail(strict=True, reason=LATER[name])] if name in LATER else []
        yield pytest.param(name, owner, marks=marks, id=name)


@pytest.mark.parametrize(("name", "owner"), list(_constant_cases()))
def test_constant_has_one_definition(name: str, owner: str | None) -> None:
    got = _defs(name)
    assert got == ({owner} if owner else set()), f"{name}: defined in {sorted(got)}"


# Roles: (concept, defining files, the one owner); the case fails when a second module defines the concept.
# Roles whose second copy still exists: the strict xfail states that copy (it fails once the copy is gone).
ROLE_XFAIL: dict[str, str] = {
    "calib-writer": "host/cal/calib.py still defines save(); calstore.update is the one writer",
}
ROLES: list[tuple[str, set[str], set[str], str]] = [
    ("calibration: calib.save is retired (calstore.update writes)", _defs("save") & {"host/cal/calib.py"}, set(),
     "calib-writer"),
    ("serial port: one opener (host/link/linkio.py)", _opened_serial(), {"host/link/linkio.py"}, "serial-opener"),
    ("motion: min-jerk is one curve", _defs("min_jerk", "minjerk", "min_jerk_u"), {"core/profile.py"}, "min-jerk"),
    ("motion: smoothstep is one curve", _defs("smoothstep"), {"core/profile.py"}, "smoothstep"),
    ("geometry: one Rodrigues", _defs("rot", "rotvec", "rodrigues", "rot_vec", "_rot", "_turn", "rot_into"), {"core/rot.py", "space/ik.py"},
     "rodrigues"),  # (space/ik.py rot_into: the numba kernels' form, writing into R)
    ("geometry: one angle wrap", _defs("wrap", "_wrap", "wrap_deg"), {"core/angle.py", "space/ik.py", "space/nbclear.py", "kin/crankkernel.py"},
     "wrap"),  # (the three numba kernels inline their own: ik/crankkernel atan2 forms, nbclear's floor form)
    ("message: one JSON-number check", _defs("is_number", "_num"), {"host/refused.py", "host/profiles.py",
     "vision/camd_http.py"}, "is-number"),  # (the _num of profiles and camd_http read a field with its range or default)
    ("refusal: one class", _defs("Refused"), {"host/refused.py"}, "refused"),
    ("stream: one filter", _defs("StreamFilter"), {"host/setpoint.py"}, "stream-filter"),
    ("move: one planner", _defs("plan_move", "start_ramp"), {"host/planning.py"}, "move-planner"),
    ("script: one runner", {f for f in _defs("ScriptRun", "Run") if f.startswith("host/")}, {"host/scriptrun.py"}, "script-runner"),
    ("rig map: one", _defs("to_crank", "to_target", "th_q", "theta_of"), {"host/cranklevel/rigmap.py"}, "rig-map"),
    ("engine: one controller (Host); allowed: the crank-level Engine, for benches without a top plate", _defs("Host", "Engine"),
     {"host/host.py", "host/cranklevel/rigengine.py"}, "one-engine"),
    ("record: sp2.tape/1 is written in one place", _files_with("sp2.tape/1"), {"host/tapes/tape.py"}, "tape-format"),
    ("record: hwc.run/1 is built and written in one place", _run_writers(), {"host/tapes/tape_export.py"}, "run-format"),
    ("FK: CrankIK is one class", _defs("CrankIK"), {"kin/crank.py"}, "crankik"),
    ("FK: pose_rotation is one function", _defs("pose_rotation"), {"kin/crank.py"}, "pose-rotation"),
    ("pose: one Rz·Ry·Rx forward and one inverse (the kernels)", _defs("rpy_matrix", "euler_rpy"), {"kin/crankkernel.py"},
     "rpy-convention"),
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
    "space/ik.py": "numba kernel (@njit inline): cannot call core.angle.wrap, a plain-Python function",
}


def _callee(f: ast.expr) -> str | None:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None


def _inline_wraps() -> set[str]:
    """Files outside core/angle.py that write arctan2(sin(x), cos(x)) with one x (np.* or math.*, any module prefix)."""
    out = set()
    for rel, tree in _trees().items():
        if rel == "core/angle.py":
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and _callee(n.func) in {"arctan2", "atan2"} and len(n.args) == 2:  # np.arctan2 and math.atan2
                s, c = n.args
                if (isinstance(s, ast.Call) and isinstance(c, ast.Call) and _callee(s.func) == "sin" and _callee(c.func) == "cos"
                        and len(s.args) == 1 and len(c.args) == 1 and ast.dump(s.args[0]) == ast.dump(c.args[0])):
                    out.add(rel)
    return out


def test_the_angle_wrap_is_inline_only_in_the_allow_listed_kernels() -> None:
    """core/angle.py wrap is the one owner; a new inline copy fails here, and so does an allow-list entry whose copy is gone."""
    assert _inline_wraps() == set(INLINE_WRAP_KERNELS), f"inline wraps: {sorted(_inline_wraps())}"


def test_the_recorded_run_classes_name_what_they_hold():
    """The served recording (host/served/realrecord.py ServedRecording) and the tape read back (host/tapes/tape.py TapeFile) are not both `Recording`."""
    assert _defs("Recording") == set()


def test_the_crankrig_package_is_gone_its_modules_are_the_one_stack():
    """host/crankrig is gone; its parts are the one stack's modules."""
    assert not (ROOT / "host" / "crankrig").exists()
    for f in ("cranklevel/rigengine", "cranklevel/admit", "scriptrun", "safety/recover", "cranklevel/rigverbs", "refused", "cranklevel/rigmap", "cranklevel/rigdata"):
        assert (ROOT / "host" / f"{f}.py").exists(), f


def test_the_ladder_is_one_module():
    assert _defs("begin", "step") and all(p.startswith("host/safety/recover.py") for p in _defs("_qok"))


def test_one_power_handler():
    """The verb table's power dispatches to one module-level function (host/powerverb.py); the machines' own methods named power are
    the machine interface, not the verb."""
    found = {rel for rel, tree in _trees().items() if rel.startswith("host/")
             for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "power"}
    assert found == {"host/powerverb.py"}, found
