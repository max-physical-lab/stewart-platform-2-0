"""A hand-written fake (`SimpleNamespace`) named for a product object carries only names that object has (#993): a field the product renamed
or removed fails here, in the commit that does it. The shared stand-ins are tests/test_stub_conformance.py's; a fake `live` is never written by
hand (live_stub builds the real class, so a field the product adds is there too). Source only: lint's rules stage runs this, on each test file's
fakes as tests/scanfacts.py caches them (parsing all ~800 test files twice was 36 of the stage's ~60 s, 12-14)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from tests.scanfacts import scan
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


def _fake_calls(rel: str, tree: ast.Module) -> list[list[Any]]:
    """[role, line, the keyword names] of each fake in one file (`_fakes`): the per-file fact the cache keeps."""
    return [[role, call.lineno, [k.arg for k in call.keywords if k.arg is not None]] for role, call in _fakes(tree)]


def _unknown(fakes: list[list[Any]], surfaces: dict[str, set[str]]) -> list[str]:
    return [f"{line} {role}.{k}" for role, line, keys in fakes if role in surfaces for k in keys if k not in surfaces[role] | RECORDS.get(role, set())]


def _tests() -> dict[str, list[list[Any]]]:
    files = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("*.py"))
    return scan(__file__, files, _fake_calls, data=("MACHINES", "ROLES", "RECORDS"))


def test_a_hand_written_fake_names_only_what_its_class_has() -> None:
    surfaces = {role: set().union(*(_names(*where) for where in classes)) for role, classes in ROLES.items()}
    bad = {name: b for name, fakes in _tests().items() if (b := _unknown(fakes, surfaces))}
    assert not bad, f"the product has no such field or method (renamed or removed): {bad}"


def test_no_live_is_written_by_hand() -> None:
    bad = {name: lines for name, fakes in _tests().items() if (lines := [line for role, line, _ in fakes if role == "live"])}
    assert not bad, f"use tests/livestub.py live_stub (the real RealLive: it has what the product reads), file: lines: {bad}"


def test_a_removed_name_and_a_hand_written_live_are_seen() -> None:
    src = "host = SimpleNamespace(mode=1, gone=2)\nf(session=SimpleNamespace(st=1))\nother = SimpleNamespace(gone=1)\nx.live = SimpleNamespace(a=1)\n"
    fakes = _fake_calls("t.py", ast.parse(src))
    assert _unknown(fakes, {"host": {"mode"}, "session": set()}) == ["1 host.gone"]
    assert [line for role, line, _ in fakes if role == "live"] == [4]
