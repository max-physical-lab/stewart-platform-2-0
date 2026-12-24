"""CLAUDE.md rule 1 (`python`/`python3` never bare, `uv run` always): a hint the system prints for someone to copy never starts a command with the bare
interpreter (#813: slipwatch's REMEASURE). argparse's `prog=` names the module in its usage line and is not a command to copy."""

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("host/*.py", "tools/*.sh", "deploy/*.sh", "tools/hooks/*")
BARE = re.compile(r"(?<!uv run )(?<![\w./-])python3? (-m |[\w./-]+\.py)")


def _skipped(tree: ast.AST) -> set[int]:
    """The ids of the nodes that are not hints: docstrings and what a `prog=` keyword or a `PROG` assignment holds."""
    skip: set[int] = set()
    for n in ast.walk(tree):
        if (
            isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body
            and isinstance(n.body[0], ast.Expr)
        ):
            skip.add(id(n.body[0].value))
        if isinstance(n, ast.keyword) and n.arg == "prog":
            skip.update(id(x) for x in ast.walk(n.value))
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PROG" for t in n.targets):
            skip.update(id(x) for x in ast.walk(n.value))
    return skip


def _strings(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, text) of every string constant that is not a docstring or a `prog=` / `PROG` value."""
    skip = _skipped(tree)
    return [
        (n.lineno, n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip
    ]


def test_no_string_in_host_tells_someone_to_run_a_bare_python():
    found = []
    for path in sorted((ROOT / "host").rglob("*.py")):
        for line, text in _strings(ast.parse(path.read_text())):
            if BARE.search(text):
                found.append(f"{path.relative_to(ROOT)}:{line}: {text[:80]!r}")
    assert not found, "write `uv run python …`: " + "; ".join(found)


def test_the_guard_sees_the_one_it_was_written_for():
    assert BARE.search("python -m host.analysis.imurec level NAME") and not BARE.search(
        "uv run python -m host.analysis.imurec level NAME"
    )


# The same rule for what runs, not what is printed (#1274): shell scripts, the git hooks and package.json scripts. A comment line is not run.
SCRIPT_BARE = re.compile(r"(?<!uv run )(?<![\w./$-])python3? (?=-|[\w./$\"-]+\.py)")


def _script_commands() -> list[tuple[str, int, str]]:
    """(file, line, text) of every command in a shell script, git hook or package.json script."""
    out: list[tuple[str, int, str]] = []
    for path in sorted([*ROOT.glob("tools/*.sh"), *ROOT.glob("deploy/*.sh"), *ROOT.glob("tools/hooks/*")]):
        for i, text in enumerate(path.read_text().splitlines(), 1):
            if text.lstrip() and not text.lstrip().startswith("#"):
                out.append((str(path.relative_to(ROOT)), i, text))
    scripts = json.loads((ROOT / "package.json").read_text()).get("scripts", {})
    out.extend(("package.json", 0, f"{name}: {cmd}") for name, cmd in scripts.items())
    return out


def _bare_run(text: str) -> bool:
    """A bare interpreter in the command, not one that `uv run` (with its own flags) starts."""
    return any("uv run" not in text[: m.start()] for m in SCRIPT_BARE.finditer(text))


def test_no_script_runs_a_bare_python():
    found = [f"{f}:{i}: {t.strip()[:80]!r}" for f, i, t in _script_commands() if _bare_run(t)]
    assert not found, "run it as `uv run python …`: " + "; ".join(found)


def test_the_script_guard_sees_a_bare_run_and_not_a_uv_one():
    assert _bare_run("python3 -m host.x") and _bare_run('python "$f.py"')
    assert not _bare_run("uv run python -m host.x") and not _bare_run("uv run python3 tools/x.py")
    assert not _bare_run("C() { uv run --frozen --no-sync python -m host.client $@ }")
