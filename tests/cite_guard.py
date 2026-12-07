"""The file-citation guard's logic: a file reference in a code comment or docstring, or in a backticked span of a Markdown doc,
must land on a file the reader can open.

A cite resolves when it is (1) a path from the repo root, (2) a path from the citing file's directory, (3) for a bare name (no
directory part), the one file of that name in the repo or in the installed hwc package, or (4) for `hwc/...`, a file of the
installed hwc package. The installed package is checked against the rev uv.lock pins (tests/test_repo_rules.py), so the answer
does not depend on the machine. Generated outputs are not tracked: name them in prose.
"""

from __future__ import annotations

import ast
import io
import posixpath
import re
import tokenize
from collections import defaultdict
from collections.abc import Iterable

# A cite: an optional ../ chain, optional directories, a name with a known extension. Not preceded by a path or URL character.
PATH_CITE = re.compile(
    r"(?<![\w./:@+-])((?:\.\./)*(?:[A-Za-z0-9_.\-]+/)*[A-Za-z0-9_.\-]+\.(?:py|js|mjs|c|h|sh|json|md|html|css|step|"
    r"toml|txt|csv|yaml|yml|ts|stl|glb|xml|plist|service|pyi)(?:\.gz|\.in)?)(?![\w/])"
)
CODE_SUFFIXES = (".py", ".js", ".mjs", ".c", ".h", ".sh")
DOC_SUFFIXES = (".md",)  # a Markdown doc: its backticked paths are cites (see _md_spans)


class Index:
    """What a cite may land on: the tracked repo paths, and the installed hwc package's paths as `hwc/...`."""

    def __init__(self, tracked: Iterable[str], hwc: Iterable[str]) -> None:
        self.tracked = frozenset(tracked)
        self.hwc = frozenset(hwc)
        self.by_name: defaultdict[str, list[str]] = defaultdict(list)
        for p in sorted(self.tracked | self.hwc):
            self.by_name[posixpath.basename(p)].append(p)


def resolves(ref: str, citing: str, index: Index) -> bool:
    """True when `ref`, cited from the file `citing`, lands on a file (the four forms of the module docstring)."""
    norm = posixpath.normpath(ref)
    if norm in index.tracked or posixpath.normpath(posixpath.join(posixpath.dirname(citing), ref)) in index.tracked:
        return True
    if "/" in ref:  # a directory cite: from the repo root or the citing directory (above), or the hwc package
        return norm in index.hwc
    return len(index.by_name.get(ref, ())) == 1  # a bare name: exactly one file of that name (an ambiguous one is no landing)


def stale_in(sources: Iterable[tuple[str, str]], index: Index) -> list[str]:
    """`file:line -> ref` for each cite in the comments of `sources` (file, text) that does not resolve."""
    bad = []
    for f, src in sources:
        for line, text in comments_of(f, src):
            for m in PATH_CITE.finditer(text):  # the line of the cite itself, also inside a docstring or a block comment
                if not resolves(m.group(1), f, index):
                    bad.append(f"{f}:{line + text.count(chr(10), 0, m.start())} -> {m.group(1)}")
    return bad


def comments_of(f: str, src: str) -> list[tuple[int, str]]:
    """(line, text) of the comments and docstrings of one code file, by its language; of a Markdown doc, its backticked spans."""
    if f.endswith(".md"):
        return _md_spans(src)
    if f.endswith(".py"):
        return _py_comments(src)
    return _sh_comments(src) if f.endswith(".sh") else _c_like_comments(src)


def _md_spans(src: str) -> list[tuple[int, str]]:
    """(line, text) of each backticked path in a Markdown doc: one word with a directory part. Not checked: a bare file name
    (shorthand for prose; many files share one), a span with spaces (a quote), a template with `<...>` and a glob with `*`."""
    return [
        (n, m.group(1))
        for n, ln in enumerate(src.splitlines(), 1)
        for m in re.finditer(r"`([^`\n]+)`", ln)
        if "/" in m.group(1) and not re.search(r"[\s<*]", m.group(1))
    ]


def _c_like_comments(src: str) -> list[tuple[int, str]]:
    """(line, text) of each // and /* */ comment, skipping string and template literals (C, JS)."""
    out: list[tuple[int, str]] = []
    i, line, n = 0, 1, len(src)
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
        elif src.startswith("//", i):
            end = src.find("\n", i)
            end = n if end < 0 else end
            out.append((line, src[i:end]))
            i = end
            continue
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out.append((line, src[i:end]))
            line += src.count("\n", i, end)
            i = end
            continue
        elif c in "\"'`":
            j = i + 1
            while j < n and src[j] != c and not (src[j] == "\n" and c != "`"):
                j += 2 if src[j] == "\\" else 1
            line += src.count("\n", i, j)
            i = j + 1
            continue
        i += 1
    return out


def _py_comments(src: str) -> list[tuple[int, str]]:
    """(line, text) of each # comment and each docstring (module, class, function)."""
    out = [(t.start[0], t.string) for t in tokenize.generate_tokens(io.StringIO(src).readline) if t.type == tokenize.COMMENT]
    for node in ast.walk(ast.parse(src)):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            out.append((node.body[0].lineno, node.body[0].value.value))
    return out


def _sh_comments(src: str) -> list[tuple[int, str]]:
    return [(n, m.group(1)) for n, ln in enumerate(src.splitlines(), 1) if (m := re.search(r"(?:^|\s)(#.*)$", ln))]
