"""CLAUDE.md §9 (convergence): a commit may not weaken a test without saying why. Judges each commit of base..head.

    uv run python -I tools/test_weaken_check.py <base> <head>   # exit 0 ok (silent); 1 a commit needs a trailer or a refactor changed a test (named, with the trailer to add); 2 usage or git failure

What is judged, per commit, over the test scope SCOPE (one place):
- weakened: an assertion line removed with no identical line added back in the same commit (pure moves and renames of the same text pass).
- skip: a skip marker added with no identical one removed (pytest.mark.skip/skipif/xfail, pytest.skip(, #[ignore], it.skip, test.skip).
- whole removal: the net count of assertion lines or of test definitions goes down (a deleted file counts through its removed lines).
- needs `Test-removed: <feature gone | covered by <path>::<test>>` for a whole removal or a skip; `covered by` must name a path that exists in the commit.
- needs `Test-removed:` or `Test-changed: <why> (Fixes #N | Refs #N)` for a changed assertion (same count, different text).
- a refactor (subject `refactor…` or trailer `Refactor: true`) fails if any assertion, skip or test definition changes, whatever the trailers say.
Known limit: a semantic loosening of an unchanged line (a tolerance constant) is not seen; that is process (CLAUDE.md §9).
"""

from __future__ import annotations

import re
import subprocess
import sys
import ast
from collections import Counter
from dataclasses import dataclass

# The test scope, one place: (path regex, language). rs-src counts only in a file that has #[cfg(test)] (its test module).
SCOPE = [
    (re.compile(r"^tests/.*\.py$"), "py"),
    (re.compile(r"^tests/.*\.(mjs|cjs|js|ts)$"), "js"),
    (re.compile(r"^rtcore/.*/tests/.*\.rs$"), "rs"),
    (re.compile(r"^rtcore/(?:.*/src|machines)/.*\.rs$"), "rs-src"),
    (re.compile(r"^firmware/[^/]+/test/ut_[^/]*\.(c|h)$"), "c"),
]
TOP = ["tests", "rtcore", "firmware"]  # git pathspec that covers every SCOPE regex

RS_ASSERT = re.compile(r"\bassert(_eq|_ne)?!\(")
ASSERT = {
    "py": re.compile(r"^\s*assert\b"),
    "js": re.compile(r"\bassert\.\w|\bassert\(|\bexpect\(|\bok\("),
    "rs": RS_ASSERT,
    "rs-src": RS_ASSERT,
    "c": re.compile(r"\bCHECK(_BYTES)?\("),
}
DEF = {
    "py": re.compile(r"^\s*(async\s+)?def test_"),
    "js": re.compile(r"^\s*(it|test)\("),
    "rs": re.compile(r"#\[(tokio::)?test\]"),
    "rs-src": re.compile(r"#\[(tokio::)?test\]"),
    "c": re.compile(r"^static void \w+\(void\)"),
}
SKIP = re.compile(
    r"pytest\.mark\.(skip|skipif|xfail)\b|pytest\.skip\(|skipTest\(|#\[ignore\]|\b(it|test|describe)\.skip\(|\bx(it|test)\("
)
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
REMOVED = re.compile(r"^Test-removed:[ \t]*(.+?)[ \t]*$", re.M)
CHANGED = re.compile(r"^Test-changed:[ \t]*(.+?)[ \t]*\((?:Fixes|Refs) #\d+\)[ \t]*$", re.M)
REFACTOR_TRAILER = re.compile(r"^Refactor:[ \t]*true\b", re.M | re.I)
REFACTOR_SUBJECT = re.compile(r"^refactor\b", re.I)
MAX_LINES = 8  # lines printed per commit before "and more"


@dataclass(frozen=True)
class Line:
    side: str  # "-" removed (lineno in the parent), "+" added (lineno in the commit)
    path: str
    lineno: int
    lang: str
    text: str

    def where(self) -> str:
        verb = "removed" if self.side == "-" else "added"
        return f"{self.path}:{self.lineno} {verb} `{self.text}`"


@dataclass(frozen=True)
class Judged:
    weak: list[Line]  # assertion removed with no identical line added back
    strengthened: list[Line]  # assertion added with no identical line removed
    new_skip: list[Line]  # skip marker added with no identical one removed
    gone_defs: list[Line]  # test definition removed with no identical one added
    def_churn: list[Line]  # test definition removed or added with no identical counterpart (renames included)
    net_asserts: int
    net_defs: int

    def refactor_changes(self) -> list[Line]:
        return [*self.weak, *self.strengthened, *self.new_skip, *self.def_churn]


def _git(cwd: str | None, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def _lang(path: str) -> str | None:
    return next((lang for rx, lang in SCOPE if rx.match(path)), None)


def _in_parent_or_commit(cwd: str | None, c: str, path: str) -> str:
    """The file's text in the commit, or in its parent for a deleted file; "" when neither has it."""
    for rev in (c, f"{c}^"):
        r = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=cwd, capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
    return ""


def _scope_lines(cwd: str | None, c: str) -> list[Line]:
    """The removed and added lines of commit c that fall in the test scope (renames detected, no context)."""
    out = _git(cwd, "show", "-M", "-U0", "--format=", "--no-color", c, "--", *TOP)
    lines: list[Line] = []
    path, lang, old, new, in_hunk = "", None, 0, 0, False
    for raw in out.splitlines():
        if raw.startswith("diff --git "):
            path = raw.rsplit(" b/", 1)[-1]
            lang = _lang(path)
            if lang == "rs-src" and "#[cfg(test)]" not in _in_parent_or_commit(cwd, c, path):
                lang = None
            in_hunk = False
        elif raw.startswith("@@"):
            m = HUNK.match(raw)
            if m is None:
                raise ValueError(f"unexpected hunk header: {raw}")
            old, new, in_hunk = int(m[1]), int(m[2]), True
        elif in_hunk and lang and raw[:1] in ("-", "+"):
            if raw[0] == "-":
                lines.append(Line("-", path, old, lang, raw[1:].strip()))
                old += 1
            else:
                lines.append(Line("+", path, new, lang, raw[1:].strip()))
                new += 1
    return lines


def _unmatched(lines: list[Line], other: list[Line]) -> list[Line]:
    """The lines of `lines` whose text is not matched by an identical line of `other` (a multiset, so a move passes)."""
    budget = Counter(line.text for line in other)
    kept = []
    for line in lines:
        if budget[line.text]:
            budget[line.text] -= 1
        else:
            kept.append(line)
    return kept


def _pick(lines: list[Line], table: dict[str, re.Pattern[str]]) -> list[Line]:
    return [line for line in lines if table[line.lang].search(line.text)]


def _judge(lines: list[Line]) -> Judged:
    rem = [line for line in lines if line.side == "-"]
    add = [line for line in lines if line.side == "+"]
    a_rem, a_add = _pick(rem, ASSERT), _pick(add, ASSERT)
    d_rem, d_add = _pick(rem, DEF), _pick(add, DEF)
    s_rem = [line for line in rem if SKIP.search(line.text)]
    s_add = [line for line in add if SKIP.search(line.text)]
    return Judged(
        weak=_unmatched(a_rem, a_add),
        strengthened=_unmatched(a_add, a_rem),
        new_skip=_unmatched(s_add, s_rem),
        gone_defs=_unmatched(d_rem, d_add),
        def_churn=[*_unmatched(d_rem, d_add), *_unmatched(d_add, d_rem)],
        net_asserts=len(a_add) - len(a_rem),
        net_defs=len(d_add) - len(d_rem),
    )


def _exists(cwd: str | None, c: str, path: str) -> bool:
    return subprocess.run(["git", "cat-file", "-e", f"{c}:{path}"], cwd=cwd, capture_output=True).returncode == 0


def _removed_ok(cwd: str | None, c: str, body: str) -> bool:
    for value in REMOVED.findall(body):
        if value.startswith("covered by "):
            target = value[len("covered by ") :].split("::")[0].strip()
            if target and _exists(cwd, c, target):
                return True
        elif value:
            return True  # a named feature that is gone
    return False


def _changed_ok(body: str) -> bool:
    return any(why.strip() for why in CHANGED.findall(body))


def _report(c: str, offending: list[Line], trailer: str) -> list[str]:
    out = [f"test_weaken_check: {c[:12]} weakens a test: {line.where()}" for line in offending[:MAX_LINES]]
    if len(offending) > MAX_LINES:
        out.append(f"  and {len(offending) - MAX_LINES} more")
    out.append(f"  add to the commit message: {trailer}")
    return out


def _refactor_msgs(c: str, j: Judged) -> list[str]:
    changed = j.refactor_changes()
    if not changed:
        return []
    out = [
        f"test_weaken_check: {c[:12]} is a refactor but changes test code: {line.where()}"
        for line in changed[:MAX_LINES]
    ]
    out.append(
        "  a refactor changes no assertion, skip or test definition: split the test change into its own commit (CLAUDE.md §9)"
    )
    return out


def _trailer_msgs(cwd: str | None, c: str, body: str, j: Judged) -> list[str]:
    need_removed = j.net_asserts < 0 or j.net_defs < 0 or bool(j.new_skip)
    need_changed = bool(j.weak)
    if need_removed and not _removed_ok(cwd, c, body):
        offending = [*j.weak, *j.new_skip, *j.gone_defs]
        return _report(c, offending, "Test-removed: <feature gone | covered by <path>::<test>>")
    if need_changed and not need_removed and not (_changed_ok(body) or _removed_ok(cwd, c, body)):
        return _report(c, j.weak, "Test-changed: <why> (Fixes #N | Refs #N)")
    return []


def _show(cwd: str | None, rev: str, path: str) -> str | None:
    r = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=cwd, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _assert_asts(src: str) -> Counter[str] | None:
    """The ast.dump of every assert in a Python file (no line numbers): equal multisets mean the same assertions in any layout."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    return Counter(ast.dump(node) for node in ast.walk(tree) if isinstance(node, ast.Assert))


def _reformat_only(cwd: str | None, c: str, lines: list[Line]) -> list[Line]:
    """Drops the assert lines of a Python file whose asserts are AST-equal before and after c: a re-wrap is not a change."""
    kept = []
    for path in sorted({line.path for line in lines if line.lang == "py"}):
        before = _assert_asts(_show(cwd, f"{c}^", path) or "")
        after = _assert_asts(_show(cwd, c, path) or "")
        if before is not None and before == after:
            kept.append(path)
    return [line for line in lines if not (line.path in kept and line.lang == "py" and ASSERT["py"].search(line.text))]


def _violations_for(cwd: str | None, c: str) -> list[str]:
    lines = _reformat_only(cwd, c, _scope_lines(cwd, c))
    if not lines:
        return []
    subject = _git(cwd, "log", "-1", "--format=%s", c).strip()
    body = _git(cwd, "log", "-1", "--format=%B", c)
    j = _judge(lines)
    if REFACTOR_SUBJECT.match(subject) or REFACTOR_TRAILER.search(body):
        return _refactor_msgs(c, j)
    return _trailer_msgs(cwd, c, body, j)


def violations(base: str, head: str, cwd: str | None = None) -> list[str]:
    """Messages for the commits of base..head that weaken a test without the trailer, or a refactor that changes one."""
    out: list[str] = []
    for c in _git(cwd, "rev-list", "--reverse", "--no-merges", f"{base}..{head}").split():
        out += _violations_for(cwd, c)
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: test_weaken_check.py <base> <head>", file=sys.stderr)
        return 2
    try:
        bad = violations(argv[0], argv[1])
    except subprocess.CalledProcessError as err:
        print(f"test_weaken_check: git failed: {err.stderr}", file=sys.stderr)
        return 2
    for msg in bad:
        print(msg, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
