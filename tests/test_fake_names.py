"""A hand-written fake (`SimpleNamespace`) named for a product object carries only names that object has (#993): a field the product renamed
or removed fails here, in the commit that does it. The shared stand-ins are tests/test_stub_conformance.py's; a fake `live` is never written by
hand (live_stub builds the real class, so a field the product adds is there too). Source only: lint's ratchets stage runs this."""

from __future__ import annotations

import ast
from pathlib import Path

from tests.test_stub_conformance import class_def, surface_of

ROOT = Path(__file__).resolve().parent.parent
MACHINES = [  # what a served session drives: the protocols and the classes behind them
    ("host/machine/machine.py", "MachineView"),
    ("host/machine/machine.py", "ServedMachine"),
    ("host/machine/realmachine.py", "RealMachine"),
    ("host/emu/cmachine.py", "CMachine"),
    ("host/machine/absent.py", "AbsentMachine"),
]
ROLES = {  # the name a fake is bound or passed as -> the product classes it may stand for
    "session": [("host/served/realsession.py", "Session")],
    "runner": [("host/served/realrun.py", "RealRunner")],
    "host": [("host/session/host.py", "Host")],
    "eng": [("host/cranklevel/rigengine.py", "Engine")],
    "machine": MACHINES,
    "calib": [("host/link/calmodel.py", "Calib")],
}
RECORDS = {"session": {"st"}}  # a test's own records, hung on a fake and read back by the test


def _callee(node: ast.Call) -> str:
    f = node.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _fakes(tree: ast.AST) -> list[tuple[str, ast.Call]]:
    """(role, call) of every `SimpleNamespace(...)` bound to a name or passed as a keyword: `live = …`, `x.session = …`, `host=…`."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg:
            pairs = [(node.arg, node.value)]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            pairs = [(getattr(t, "id", getattr(t, "attr", "")), node.value) for t in targets]
        else:
            continue
        found += [(role, v) for role, v in pairs if isinstance(v, ast.Call) and _callee(v) == "SimpleNamespace"]
    return found


def _names(path: str, name: str) -> set[str]:
    """surface_of, and the annotated fields with no default (a dataclass's or a protocol's)."""
    return surface_of(path, name) | {n.target.id for n in class_def(path, name).body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}


def _unknown(tree: ast.AST, surfaces: dict[str, set[str]]) -> list[str]:
    bad = []
    for role, call in _fakes(tree):
        if role in surfaces:
            bad += [f"{call.lineno} {role}.{k.arg}" for k in call.keywords if k.arg is not None and k.arg not in surfaces[role] | RECORDS.get(role, set())]
    return bad


def _tests() -> dict[str, ast.Module]:
    return {p.name: ast.parse(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "tests").glob("*.py"))}


def test_a_hand_written_fake_names_only_what_its_class_has() -> None:
    surfaces = {role: set().union(*(_names(*where) for where in classes)) for role, classes in ROLES.items()}
    bad = {name: b for name, tree in _tests().items() if (b := _unknown(tree, surfaces))}
    assert not bad, f"the product has no such field or method (renamed or removed): {bad}"


def test_no_live_is_written_by_hand() -> None:
    bad = {name: lines for name, tree in _tests().items() if (lines := [c.lineno for role, c in _fakes(tree) if role == "live"])}
    assert not bad, f"use tests/livestub.py live_stub (the real RealLive: it has what the product reads), file: lines: {bad}"


def test_a_removed_name_is_seen() -> None:
    src = "host = SimpleNamespace(mode=1, gone=2)\nf(session=SimpleNamespace(st=1))\nother = SimpleNamespace(gone=1)\n"
    assert _unknown(ast.parse(src), {"host": {"mode"}, "session": set()}) == ["1 host.gone"]
