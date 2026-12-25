"""Two doors on the machine, read from the production sources (each file's facts come from one walk, cached by its content: tests/scanfacts.py).

Pose control enters by three kinds of verb only (CLAUDE.md rule 10): a script or a job that installs a motion itself would move the machine
past the checks those verbs make. The verb table's `power` has one handler: a second one would enable or release past host/safety/powerrules.py."""

from __future__ import annotations

import ast
import functools
from pathlib import Path
from typing import Any

from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # any Python change can install a motion (source/affected.py)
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
CALLED = ("drive", "start_run")  # the attribute calls `_calls` may ask about


def _callee(f: ast.expr) -> str | None:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None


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
    return {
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
    "MOTION_INSTALLS",
    "DRIVERS",
    "STOPS",
    "SIMULATED",
)


@functools.cache
def _facts() -> dict[str, dict[str, Any]]:
    """rel -> _file_facts of every production module."""
    files = [p.relative_to(ROOT).as_posix() for pkg in PKGS for p in sorted((ROOT / pkg).rglob("*.py"))]
    return scan(__file__, files, _file_facts, data=RULE_DATA)


def test_one_power_handler():
    """The verb table's power dispatches to one module-level function (host/session/powerverb.py); the machines' own methods named power are
    the machine interface, not the verb."""
    found = {rel for rel, facts in _facts().items() if facts["power"] and rel.startswith("host/")}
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
STOPS = {
    "host/served/realhold.py",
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


def test_pose_control_enters_only_by_stream_balance_move_and_script():
    found = _mode_installs()
    assert set(found) == set(MOTION_INSTALLS) | STOPS | SIMULATED, sorted(found)
    for rel in STOPS:
        assert set(found[rel]) <= {"Hold", "stop_mode"}, f"{rel}: a stop installs a motion"
    assert _calls("drive") == DRIVERS, sorted(_calls("drive"))
    assert _calls("start_run") == set(), sorted(_calls("start_run"))
