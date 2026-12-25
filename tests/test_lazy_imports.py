"""A function-level first-party import says why it is lazy: `# lazy: <reason>` on its first line. The reasons that hold are a heavy
library it defers (mujoco, coal, numba, scipy, cv2, matplotlib, aiohttp…, reached through its target's import-time closure) or an
import cycle it breaks; a lazy import that has neither reason is hoisted to the top of its module. The count of unannotated
function-level first-party imports is ratcheted per package: BUDGET is the measured count and must equal it, so a new one fails and a
fixed one fails until BUDGET is lowered."""

import ast
import tomllib
from collections import Counter
from pathlib import Path

from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = (
    "*.py",
    "pyproject.toml",
)  # any Python change can add or fix a function-level import; the packages come from pyproject.toml
PACKAGES = tuple(tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["importlinter"]["root_packages"])
BUDGET = {  # package directory -> unannotated function-level first-party imports (measured; lower it when one is fixed)
    "host/cal": 0,
    "host/client": 1,
    "tools": 8,
    "host/safety": 0,
    "host/served": 0,
    "host/session": 29,
    "host/tools": 2,
    "ident": 1,
    "space": 22,
}


def _is_first_party(node):
    if isinstance(node, ast.ImportFrom):
        return bool(node.level) or (node.module or "").split(".")[0] in PACKAGES
    return any(a.name.split(".")[0] in PACKAGES for a in node.names)


def _unannotated(rel: str, text: str) -> int:
    """The function-level first-party imports of one module whose first line has no `# lazy:` comment (a pure function of its text:
    tests/scanfacts.py caches it by content)."""
    lines = text.splitlines()
    n = 0
    todo: list[tuple[ast.AST, bool]] = [(node, False) for node in ast.parse(text).body]
    while todo:
        node, in_function = todo.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            end = node.end_lineno or node.lineno
            has_lazy = any("# lazy:" in lines[i] for i in range(node.lineno - 1, end))
            n += in_function and _is_first_party(node) and not has_lazy
            continue
        inner = in_function or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        todo.extend((child, inner) for child in ast.iter_child_nodes(node))
    return n


def unannotated_lazy_imports() -> Counter:
    """the function-level first-party imports whose first line has no `# lazy:` comment, counted per package directory"""
    files = [path.relative_to(ROOT).as_posix() for pkg in PACKAGES for path in sorted((ROOT / pkg).rglob("*.py"))]
    counts = Counter()
    for rel, n in scan(__file__, files, _unannotated, text=True, data=("BUDGET",), extra=repr(PACKAGES)).items():
        if n:
            counts[str(Path(rel).parent)] += n
    return counts


def test_function_level_first_party_imports_carry_a_reason_and_the_count_is_ratcheted():
    counts = unannotated_lazy_imports()
    off = {p: (counts[p], BUDGET.get(p, 0)) for p in sorted(set(counts) | set(BUDGET)) if counts[p] != BUDGET.get(p, 0)}
    assert not off, (
        "unannotated function-level first-party imports (measured, budget): "
        + "; ".join(f"{p} {got} vs {want}" for p, (got, want) in off.items())
        + (
            ". More than the budget: hoist the import to the top of its module, or give it `# lazy: <heavy library or cycle>`. Fewer: lower BUDGET to the measured count (tests/test_lazy_imports.py)."
        )
    )
