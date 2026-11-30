"""One implementation per concept: the guard of docs/unify-plan/19-one-implementation.md §13 (B constants, and the roles of
§§1–8 that have a single owner). AST scans of the production packages (tests excluded); no line numbers, so edits do not
drift it. Each case asserts exactly one definition, at its owner. A copy whose removal lands in a later plan row is a
strict xfail citing that row: when the row merges the copy is gone, the case XPASSes, and its marker comes off here."""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # the AST scan reads every production module: any Python change can move a definition (source/affected.py)
PKGS = ("host", "balance", "space", "twin", "ident", "bench", "vision", "mech")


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


def _code_strings(tree: ast.Module) -> list[str]:
    """Every string constant except docstrings and other bare expression statements (a mention is not code)."""
    bare = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in bare]


def _files_with(text: str) -> set[str]:
    return {rel for rel, tree in _trees().items() if any(text in s for s in _code_strings(tree))}


def _opened_serial() -> set[str]:
    """Files that open a serial port: serial.Serial(...) or serial_for_url(...) (host/linkio.py is the one owner)."""
    out = set()
    for rel, tree in _trees().items():
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                f = n.func
                if (isinstance(f, ast.Attribute) and f.attr == "Serial") or (isinstance(f, ast.Name) and f.id == "serial_for_url"):
                    out.add(rel)
    return out


def _range_tables() -> set[str]:
    """Files of the control page that define a throw/aim range table (D3: one spec, owned by the host)."""
    return {p.relative_to(ROOT).as_posix() for p in (ROOT / "web" / "control").rglob("*.js")
            if "RANGE = {" in p.read_text() or "ENVELOPES = {" in p.read_text()}


# §13-B constants: name -> the one module that defines it (None: the name must not be defined in production at all).
OWNERS: dict[str, str | None] = {
    "RATE": "host/rate.py", "RATE_INT": "host/delivery.py", "CAN_BIT_RATE": "balance/can.py",
    "TICK": "host/fwsend.py", "DRIVE_TICK": "balance/drive.py", "CLOCK_CHUNK_S": "host/clock.py",
    "HZ": "host/rigengine.py", "FEED_HZ": "host/shadow/feed.py",
    "REPLAY_DT": "host/tape.py", "SOLVER_DT": "host/launch.py", "BOARD_DT": "ident/boardrun.py", "DT": None,
    "ZERO": "balance/kin.py", "HOME": "ident/calibrate.py", "HOME_TIMEOUT_S": "host/simulate.py", "AT_ZERO": "host/scripts.py",
    "PEAK": "ident/boardrun.py", "DEFAULT_MOVE_PEAK": None,  # gone: a move's speed is a share of MOVE_PEAK_MAX (host/rigdata.py MOVE_SPEED)
    "HOLD_ERR": "host/rigdata.py", "RAMP_ERR": "host/rigdata.py", "TH_MIN": "host/rigdata.py",  # host/crankrig dissolved (ec92f4e7, eb9d3f79)
    "TH_MAX": "host/rigdata.py", "MOVE_PEAK_MAX": "host/rigdata.py", "RUN_PEAK": "host/rigdata.py",
    "TRIM_PEAK": "host/rigdata.py", "TRAJ_TH_MAX": "host/rigdata.py",
    "EASE": "host/rigdata.py", "READ_HZ": "host/machine.py",
    "RELEASE_TILT": "host/powerrules.py", "MIN_PEAK": "host/tapestat.py", "CERTIFY_S": "host/policy.py",
    "WAY_OUT_S": "host/certify.py",
}
# a copy that a later row removes: the name's strict xfail, citing the row. X71 is the stamp day: these files are in the stamped
# closure (tools/closure-guard.py), so their renames land there, not before.
LATER: dict[str, str] = {
    "RATE": "X71 (stamp day; host/delivery.py and balance/can.py are closure) and P1.14b (Lane A: bench/recover.py RATE in rad/s)",
    "RATE_INT": "X71 (stamp day): host/delivery.py RATE → RATE_INT (closure file; with its importers)",
    "CAN_BIT_RATE": "X71 (stamp day): balance/can.py RATE → CAN_BIT_RATE (closure file)",
    "TICK": "X71 (stamp day): balance/drive.py TICK → DRIVE_TICK (closure file); fwsend's TICK stays",
    "DRIVE_TICK": "X71 (stamp day): balance/drive.py TICK → DRIVE_TICK (closure file)",
    "ZERO": "P1.14h (X71): space/kin.py `ZERO = np.zeros(6)` duplicates balance/kin.py (space/ is closure)",
    "DT": "P1.14b: host/legs/protocol.py `DT, HOME = 0.005, 16.0` (Lane A's legs series; the legs motion model is absorbed)",
    "HOME": "P1.14b: host/accept.py `HOME = [0.0] * 6` (the zero pose, not the home pose)",
}


def _constant_cases():
    for name, owner in OWNERS.items():
        marks = [pytest.mark.xfail(strict=True, reason=LATER[name])] if name in LATER else []
        yield pytest.param(name, owner, marks=marks, id=name)


@pytest.mark.parametrize(("name", "owner"), list(_constant_cases()))
def test_constant_has_one_definition(name: str, owner: str | None) -> None:
    got = _defs(name)
    assert got == ({owner} if owner else set()), f"{name}: defined in {sorted(got)}"


# §§1–8 roles: (concept, defining files, the one owner, the row that removes the rest: None when it already holds)
ROLES: list[tuple[str, set[str], set[str], str | None, str]] = [
    ("calibration: calib.save is retired (calstore.update writes)", _defs("save") & {"host/calib.py"}, set(),
     "P0.1–P0.3 (calstore and the rezero journal)", "calib-writer"),
    ("serial port: one opener (host/linkio.py)", _opened_serial(), {"host/linkio.py"}, None, "serial-opener"),
    ("motion: min-jerk is one curve", _defs("min_jerk", "minjerk"), {"host/plan.py"},
     "P1.7 (crankrig/crankmap minjerk) and P3.3 (shadow/anchor min_jerk); D1 later moves it to host/profile.py", "min-jerk"),
    ("record: sp2.tape/1 is written in one place", _files_with("sp2.tape/1"), {"host/tape.py"}, None, "tape-format"),
    ("record: hwc.run/1 is an export only", _files_with("hwc.run/1"), {"host/tape_export.py"},
     "P4.3 (D2: hwc.run/1 only as export; host/record.py and realrecord write it)", "run-format"),
    ("FK: CrankIK is one class", _defs("CrankIK"), {"balance/kin.py"}, None, "crankik"),
    ("FK: pose_rotation is one function", _defs("pose_rotation"), {"balance/kin.py"}, None, "pose-rotation"),
    ("page: the throw range table is host-owned (D3)", _range_tables(), set(),
     "19 §14 D3 (no plan row yet: the page reads hello)", "page-ranges"),
]


def _role_cases():
    for concept, got, owner, row, pid in ROLES:
        marks = [pytest.mark.xfail(strict=True, reason=row)] if row else []
        yield pytest.param(concept, got, owner, marks=marks, id=pid)


@pytest.mark.parametrize(("concept", "got", "owner"), list(_role_cases()))
def test_role_has_one_owner(concept: str, got: set[str], owner: set[str]) -> None:
    assert got == owner, f"{concept}: found in {sorted(got)}"
