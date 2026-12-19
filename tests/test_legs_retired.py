"""host/legs is retired and host.server is the one owner: one verb table, one set of safety rules, one calibration file. The legsd
control (arrive, roundtrip, traj, EASE, RUN_PEAK, TH, gate) is in no module, and the retired :8740 is nowhere in code. The retired port is read
from deploy/ops.json (its retirement note), never written here."""

import ast
import re
from pathlib import Path

from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
LEGSD_CONTROL = {"arrive", "roundtrip", "EASE", "RUN_PEAK", "TH"}  # the daemon's own names (the retired daemon's files)
CODE_DIRS = ("host", "ident", "vision", "bench", "tools", "web", "tests")


def _code_files(suffixes):
    for d in CODE_DIRS:
        for f in (ROOT / d).rglob("*"):
            if f.suffix in suffixes and "fixtures" not in f.parts and f.resolve() != Path(__file__).resolve():
                yield f


def test_host_legs_is_retired():
    assert not (ROOT / "host" / "legs").exists()


RETIRED_DAEMON = re.compile(r"legsd|legs daemon", re.IGNORECASE)


def test_no_code_names_the_retired_daemon():
    """Non-test code never names the retired daemon: a comment that names it reads as a live dependency (its history is in git)."""
    hits = [
        str(f.relative_to(ROOT))
        for f in _code_files({".py", ".js", ".mjs", ".sh"})
        if f.relative_to(ROOT).parts[0] != "tests" and RETIRED_DAEMON.search(f.read_text(errors="ignore"))
    ]
    assert not hits, hits


def _control_defs(rel: str, tree: ast.Module) -> list[str]:
    """The legsd control names a module defines at its top level (a local variable named like a verb is not a definition); cached by content."""
    out = []
    for node in tree.body:
        names = [node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else []
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        out += [n for n in names if n in LEGSD_CONTROL]
    return out


def test_each_legsd_control_name_is_defined_once_or_not_at_all():
    """A module-level definition of a legsd control name exists once in the repo (the one owner): a copy would be a second rule."""
    defs: dict[str, list[str]] = {}
    files = [str(f.relative_to(ROOT)) for f in _code_files({".py"})]
    for rel, names in scan(__file__, files, _control_defs, data=("LEGSD_CONTROL",)).items():
        for n in names:
            defs.setdefault(n, []).append(rel)
    copies = {n: where for n, where in defs.items() if len(where) > 1}
    assert not copies, copies


LEGSD_PORT = 8740  # the retired legs daemon's port (its deploy/ops.json row went in 41353fd5)


def test_the_retired_port_appears_only_in_the_retirement_note():
    port = LEGSD_PORT
    pat = re.compile(rf"(?<![0-9.]){port}(?![0-9])")  # a whole number: not a digit run in a float or a hash
    hits = [
        str(f.relative_to(ROOT))
        for f in _code_files({".py", ".js", ".mjs", ".sh"})
        if pat.search(f.read_text(errors="ignore"))
    ]
    assert not hits, hits


def _calls_rezero(rel: str, tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "rezero"
        for node in ast.walk(tree)
    )  # (cached by content)


def test_rezero_has_one_caller_the_calrun_zero_apply_verb():
    """The calibration file is written only through calrun.zero.apply (host/cal/calwrites.platform_zero -> host/calrun/rezero.py). Any other call
    to rezero() in production code is a second writer (tests may call it directly)."""
    files = [
        str(f.relative_to(ROOT))
        for d in ("host", "ident", "vision", "bench", "tools")
        for f in (ROOT / d).rglob("*.py")
        if f.name != "rezero.py" and "fixtures" not in f.parts
    ]
    callers = [rel for rel, hit in scan(__file__, files, _calls_rezero).items() if hit]
    assert sorted(set(callers)) == ["host/calrun/calwrites.py"], callers
