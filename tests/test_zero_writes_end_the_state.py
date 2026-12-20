"""Every write that doubts the zeros, or moves the running zero, ends the turns-proven state before it (host/rules/zeros.py; review #1030: a proof
taken before such a write must not stand after it). Dynamic: the doubt that a function writes is recorded with the state's flag at that moment,
and it must be False. Static: an AST scan of host/ asks every such write for an end_turns_proven call earlier in its own function, so a writer
that forgets the end fails here, not on the bench. A lift (a write of None) restores no proof and needs none. A write the scan cannot tie to an
end is listed in EXEMPT with its reason."""

import ast
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from host.calrun import zerocheck
from host.link.calmodel import Calib
from host.rules import zeros
from host.served import realsession
from tests.doubtrecorder import doubt_recorder
from tests.livestub import session_stub

ROOT = Path(__file__).resolve().parents[1]
DOUBT_ATTRS = ("zeros_unverified", "zeros_injected")  # a doubt of the zeros (host/rules/zeros.py)
# (file, function) -> why its writes need no end: the emulator and the simulator never take the state; a fresh session has no proof yet
EXEMPT: dict[tuple[str, str], str] = {
    ("host/served/realsession.py", "__init__"): "the session's own construction: a fresh machine, no proof yet",
    ("host/rules/applied.py", "trim"): "no production caller (a dead-code candidate for the zero-writer map)",
    ("host/session/siminproc.py", "assemble"): "the simulator's host: the simulated machine never takes the state",
    ("host/emu/cmachine.py", "calibrate_host"): "the emulator never takes the state",
}
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


class _FileDoc:
    """A calibration file's reader for restore_flags: read() gives the document, as CalStore's does."""

    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc

    def read(self) -> dict[str, Any]:
        return self.doc


def test_a_doubt_read_at_open_ends_the_state_before_it_is_written():
    """zerocheck.restore_flags (a restart reads the file's doubt). Mutant: the end after the write, or none."""
    m = doubt_recorder()
    doc = {"zeros": zeros.Zeros(zeros.DOUBTED, reason="doubted in the file", rev=5).to_doc()}
    zerocheck.restore_flags(m, lambda: _FileDoc(doc))
    assert m.zeros_unverified is not None
    assert m.doubts_seen == [False]


def test_a_tilt_doubt_ends_the_state_before_it_is_written(monkeypatch):
    """zerocheck.owe (the zero tilt watch doubts every leg). Mutant: the end after the write, or none."""
    m = doubt_recorder()
    monkeypatch.setattr(zerocheck, "calreads", SimpleNamespace(store=lambda _session: None))
    monkeypatch.setattr(zerocheck, "mark_unsafe", lambda _store, _e, _why: {})
    monkeypatch.setattr(zerocheck, "adopt_rev", lambda _session, _doc: None)
    zerocheck.owe(session_stub(machine=m), "the zero tilts (test)")
    assert m.zeros_unverified == "the zero tilts (test)"
    assert m.doubts_seen == [False]


def test_a_calibration_write_ends_the_state_before_the_machine_takes_it():
    """The session's calibration setter (host/served/realsession.py): every calibration write goes through it, and the state ends before the machine
    takes the new calibration. Mutant: the setter without the end. The setter is read off the class: the session it runs on needs only a
    `machine` and a `log`."""
    m = doubt_recorder()
    m.calib_states = []
    session = session_stub(machine=m, log=SimpleNamespace(calibration=lambda _calib: None))
    new = Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.001,) * 6)
    setter = realsession.Session.calib.fset
    assert setter is not None
    setter(session, new)
    assert m.calib == new
    assert m.calib_states == [False]


def _nodes_of(scope: ast.AST):
    """The nodes of a scope's own body: a nested function, class or lambda is a scope of its own, so its nodes are not yielded."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, _SCOPES):
            stack.extend(ast.iter_child_nodes(node))


def _flat(targets: Sequence[ast.expr]):
    for t in targets:
        if isinstance(t, (ast.Tuple, ast.List)):
            yield from _flat(t.elts)
        else:
            yield t


def _is_running_zero(t: ast.Attribute) -> bool:
    """`<x>.host.cal`, or `host.cal` on a local host: the Host's running zero offset (the session's Host.cal, host/served/realsession.py)."""
    v = t.value
    return t.attr == "cal" and (
        (isinstance(v, ast.Attribute) and v.attr == "host") or (isinstance(v, ast.Name) and v.id == "host")
    )


def _is_machine_calib(t: ast.Attribute) -> bool:
    """The session's calibration setter publishes the machine's calibration."""
    v = t.value
    return (
        t.attr == "calib"
        and isinstance(v, ast.Attribute)
        and v.attr == "machine"
        and isinstance(v.value, ast.Name)
        and v.value.id == "self"
    )


def _is_end(call: ast.Call) -> bool:
    """`end_turns_proven(...)`, called by name or as an attribute (`zeros.end_turns_proven(...)`)."""
    fn = call.func
    return (isinstance(fn, ast.Name) and fn.id == "end_turns_proven") or (
        isinstance(fn, ast.Attribute) and fn.attr == "end_turns_proven"
    )


def _zero_targets(node: ast.AST) -> list[ast.Attribute]:
    """The attribute targets of an assignment that change a doubt or the running zero. A lift changes neither: a plain or annotated
    write of None, and an annotation with no value (a declaration). An augmented assignment is never a lift."""
    if not isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        return []
    value = node.value  # None only for an annotation with no value
    none_value = value is None or (isinstance(value, ast.Constant) and value.value is None)
    if none_value and not isinstance(node, ast.AugAssign):
        return []
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    return [
        t
        for t in _flat(targets)
        if isinstance(t, ast.Attribute) and (t.attr in DOUBT_ATTRS or _is_running_zero(t) or _is_machine_calib(t))
    ]


def _ends_and_writes(scope: ast.AST) -> tuple[list[int], list[tuple[int, str]]]:
    """The lines of the end_turns_proven calls in a scope, and the (line, attribute) of its zero-changing writes, lifts excluded."""
    ends: list[int] = []
    writes: list[tuple[int, str]] = []
    for node in _nodes_of(scope):
        if isinstance(node, ast.Call) and _is_end(node):
            ends.append(node.lineno)
        writes += [(t.lineno, t.attr) for t in _zero_targets(node)]
    return ends, writes


def _unended_writes(rel: str, tree: ast.Module) -> tuple[set[tuple[str, str]], list[str]]:
    """The (file, function) of every zero-changing write in the module, and the ones with no end above them in their own function."""
    scopes: list[tuple[str, ast.AST]] = [("<module>", tree)]
    scopes += [(n.name, n) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    sites: set[tuple[str, str]] = set()
    bad: list[str] = []
    for name, scope in scopes:
        ends, writes = _ends_and_writes(scope)
        for line, attr in writes:
            sites.add((rel, name))
            if (rel, name) not in EXEMPT and not any(e < line for e in ends):
                bad.append(f"{rel}:{line} in {name}: writes {attr} with no end_turns_proven above it")
    return sites, bad


def test_every_zero_changing_write_in_host_ends_the_state_first():
    """The AST scan over host/. Mutant: a writer that forgets the end (the scan must name it); a scan that finds nothing (the known writers must
    be among the sites it found)."""
    sites: set[tuple[str, str]] = set()
    bad: list[str] = []
    for path in sorted((ROOT / "host").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        found, late = _unended_writes(rel, ast.parse(path.read_text(encoding="utf-8"), filename=rel))
        sites |= found
        bad += late
    assert bad == []
    known = {
        ("host/calrun/zerocheck.py", "restore_flags"),
        ("host/calrun/zerocheck.py", "owe"),
        ("host/calrun/slipguard.py", "consume"),
        ("host/calrun/rezero.py", "_publish"),
        ("host/calrun/rezero.py", "_restore_memory"),
        ("host/calrun/calwrites.py", "write"),  # restore publishes the restored zero-doubt flags
        ("host/calrun/caltrim.py", "write"),
        ("host/calrun/reconcile.py", "reconcile"),
        ("host/calrun/zerostate.py", "inject"),
        ("host/served/realsession.py", "calib"),
    }
    assert known <= sites
    assert len(sites) >= 14


def test_the_scan_flags_an_annotated_doubt_write_and_passes_the_lifts():
    """The scan's rules on a synthetic module. Mutants: AnnAssign ignored (the annotated doubt write must be flagged); the None lift read on
    Assign only (an annotated None lift, as RealMachine.__init__ writes, and a bare annotation must pass)."""
    src = (
        "class M:\n"
        "    def doubt(self):\n"
        "        self.zeros_unverified: str | None = 'doubted'\n"
        "    def lift(self):\n"
        "        self.zeros_unverified: str | None = (\n"
        "            None  # lifted: restores no proof\n"
        "        )\n"
        "    def declare(self):\n"
        "        self.zeros_unverified: str | None\n"
    )
    sites, bad = _unended_writes("host/x.py", ast.parse(src, filename="host/x.py"))
    assert sites == {("host/x.py", "doubt")}
    assert bad == ["host/x.py:3 in doubt: writes zeros_unverified with no end_turns_proven above it"]


def test_an_augmented_none_write_is_not_a_lift():
    """The lift rule covers Assign and AnnAssign only. Mutant: AugAssign exempted with the None lift (`x += None` is an operand, not a write of None)."""
    src = "class M:\n    def bump(self):\n        self.zeros_unverified += None\n"
    sites, bad = _unended_writes("host/x.py", ast.parse(src, filename="host/x.py"))
    assert sites == {("host/x.py", "bump")}
    assert bad == ["host/x.py:3 in bump: writes zeros_unverified with no end_turns_proven above it"]


def test_a_machine_calibration_write_requires_an_end():
    src = "class S:\n    def write(self):\n        self.machine.calib = value\n"
    sites, bad = _unended_writes("host/x.py", ast.parse(src, filename="host/x.py"))
    assert sites == {("host/x.py", "write")}
    assert bad == ["host/x.py:3 in write: writes calib with no end_turns_proven above it"]
