"""A read of a key the rig no longer writes fails here, with no built product and no CAD load (#696, #839).

#696 step 2 removed `platform.home` from the rig JSON (its successor is `platform.zero_placement`), but space/limits.py still read it:
every full build then died at `npm run limits` with a KeyError. The tests of that reader all need the built products under web/assets, so none ran on a bare checkout. This is a source scan (AST and text, about a second): it flags every read of a
removed key, through a local alias too (`p = rig["platform"]; p["home"]`), in the Python and in the web pages.

To retire another key, add its (outer, inner) pair to REMOVED: the read is `rig[outer][inner]`.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

SELECTED_BY = ("*.py", "*.js", "*.mjs", "*.html")  # a scan of the whole repo: a source change anywhere can add a read

REMOVED = (("platform", "home"),)  # (outer, inner): rig[outer][inner]; #696 step 2 removed platform.home


def _tracked(*suffixes: str) -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", *(f"*{s}" for s in suffixes)],
        cwd=ROOT,
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    return [ROOT / p for p in out.split("\0") if p]


def _is_key(node: ast.AST, key: str) -> bool:
    return isinstance(node, ast.Constant) and node.value == key


def _is_outer_ref(node: ast.AST, outer: str, aliases: set[str]) -> bool:
    """rig[outer] itself, or a name already bound to it."""
    return (isinstance(node, ast.Subscript) and _is_key(node.slice, outer)) or (
        isinstance(node, ast.Name) and node.id in aliases
    )


def _aliases(tree: ast.AST, outer: str) -> set[str]:
    """Names bound to rig[outer] anywhere in the module (`p = rig["platform"]`)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_outer_ref(node.value, outer, set()):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return names


def _reads_removed(node: ast.AST, outer: str, inner: str, aliases: set[str]) -> bool:
    """`rig[outer][inner]` (a subscript) or `rig[outer].get(inner)` (a call), the base also taken through an alias."""
    if isinstance(node, ast.Subscript):
        return _is_key(node.slice, inner) and _is_outer_ref(node.value, outer, aliases)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
        return _is_key(node.args[0], inner) and _is_outer_ref(node.func.value, outer, aliases)
    return False


def _py_hits(source: str, outer: str, inner: str) -> list[int]:
    """Line numbers that read rig[outer][inner]: the chained subscript, or a name bound to rig[outer] (module-wide) then subscripted or
    `.get`-ed with inner."""
    tree = ast.parse(source)
    aliases = _aliases(tree, outer)
    reads = (node for node in ast.walk(tree) if isinstance(node, (ast.Subscript, ast.Call)))
    return sorted({node.lineno for node in reads if _reads_removed(node, outer, inner, aliases)})


def _web_pattern(outer: str, inner: str) -> re.Pattern[str]:
    """JS/HTML reads: `outer.inner` or `outer["inner"]`, as the web code writes them."""
    return re.compile(rf"\b{re.escape(outer)}\s*(?:\.\s*{re.escape(inner)}\b|\[\s*['\"]{re.escape(inner)}['\"]\s*\])")


def _hits(outer: str, inner: str) -> list[str]:
    found = []
    for path in _tracked(".py"):
        found += [f"{path.relative_to(ROOT)}:{n}" for n in _py_hits(path.read_text(encoding="utf-8"), outer, inner)]
    pattern = _web_pattern(outer, inner)
    for path in _tracked(".js", ".mjs", ".html"):
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if pattern.search(line):
                found.append(f"{path.relative_to(ROOT)}:{n}")
    return found


@pytest.mark.parametrize(("outer", "inner"), REMOVED)
def test_no_source_reads_a_removed_rig_key(outer, inner):
    hits = _hits(outer, inner)
    assert not hits, f"rig[{outer!r}][{inner!r}] was removed (#696 step 2) and is still read at: {', '.join(hits)}"


def test_the_rule_flags_each_removed_read_shape_and_not_the_rebuilt_one():
    """The scan is itself tested (the mutation check): each broken shape is flagged, the successor key and an unrelated `home` are not."""
    src = (
        'p = rig["platform"]\n'  # 1: binds the alias
        'x = p["home"]["R"]\n'  # 2: read through the alias
        'y = rig["platform"]["home"]\n'  # 3: chained
        'z = p.get("home")\n'  # 4: .get through the alias
        'w = rig["platform"]["zero_placement"]\n'  # 5: the successor: not a hit
        'u = motion["home"]["pose"]\n'  # 6: another document's home: not a hit
    )
    assert _py_hits(src, "platform", "home") == [2, 3, 4]
    pattern = _web_pattern("platform", "home")
    assert pattern.search("const a = rig.platform.home.R;")
    assert pattern.search("const a = rig.platform['home'];")
    assert not pattern.search("const a = rig.platform.zero_placement;")


def test_the_scan_sees_the_tracked_tree():
    """A scan that finds no file passes vacuously: the tracked tree must be there."""
    assert any(p.name == "limits.py" for p in _tracked(".py"))
