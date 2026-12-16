"""The file-citation guard's logic: a file reference in a code comment or docstring, or in a backticked span of a Markdown doc,
must land on a file the reader can open.

A cite resolves when it is (1) a path from the repo root, (2) a path from the citing file's directory, (3) for a bare name (no
directory part), the one file of that name in the repo or in the installed hwc package, or (4) for `hwc/...`, a file of the
installed hwc package. The installed package is checked against the rev uv.lock pins (tests/test_repo_rules.py), so the answer
does not depend on the machine. Generated outputs are not tracked: name them in prose.

A Markdown doc's backticked `Class.member` is a cite too (stale_symbols): a class of the repo must have that member.
"""

from __future__ import annotations

import ast
import io
import posixpath
import re
import tokenize
from collections import defaultdict
from collections.abc import Iterable

from tests.scanfacts import scan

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
    return (
        len(index.by_name.get(ref, ())) == 1
    )  # a bare name: exactly one file of that name (an ambiguous one is no landing)


def stale_in(sources: Iterable[tuple[str, str]], index: Index) -> list[str]:
    """`file:line -> ref` for each cite in the comments of `sources` (file, text) that does not resolve."""
    return [
        f"{f}:{line} -> {ref}" for f, src in sources for line, ref in cites_of(f, src) if not resolves(ref, f, index)
    ]


def cites_of(f: str, src: str) -> list[tuple[int, str]]:
    """(line, path) of each cite in one file's comments: the line of the cite itself, also inside a docstring or a block comment."""
    return [
        (line + text.count("\n", 0, m.start()), m.group(1))
        for line, text in comments_of(f, src)
        for m in PATH_CITE.finditer(text)
    ]


def _cites(rel: str, src: str) -> list[tuple[int, str]]:
    return cites_of(rel, src)


def stale_cached(files: Iterable[str], index: Index) -> list[str]:
    """stale_in over repo files, their cites read from the cache of tests/scanfacts.py (a pure function of a file's text) and resolved here."""
    return [
        f"{f}:{line} -> {ref}"
        for f, cites in scan(__file__, files, _cites, text=True).items()
        for line, ref in cites
        if not resolves(ref, f, index)
    ]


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
    out = [
        (t.start[0], t.string)
        for t in tokenize.generate_tokens(io.StringIO(src).readline)
        if t.type == tokenize.COMMENT
    ]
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


class Classes:
    """The repo's Python classes by name: the members each defines, and its bases (a name defined twice holds both)."""

    def __init__(self, sources: Iterable[tuple[str, str]]) -> None:
        self.members: defaultdict[str, set[str]] = defaultdict(set)
        self.bases: defaultdict[str, set[str]] = defaultdict(set)
        for _, src in sources:
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.ClassDef):
                    self.members[node.name] |= _members(node)
                    self.bases[node.name] |= {ast.unparse(b).split("[")[0] for b in node.bases}

    def lacks(self, cls: str, member: str, seen: frozenset[str] = frozenset()) -> bool:
        """True when `cls` is the repo's and neither it nor a base has `member`; a base from outside the repo may have it: not lacking."""
        if cls in seen or cls in OPEN_BASES:
            return True
        if cls not in self.members or member in self.members[cls]:
            return False
        return all(self.lacks(b, member, seen | {cls}) for b in self.bases[cls])


OPEN_BASES = frozenset({"Protocol", "object", "ABC"})  # outside bases that add no member a doc would cite


def _members(cls: ast.ClassDef) -> set[str]:
    """What a class defines: its methods and class names, and the attributes its methods set on self."""
    out: set[str] = set()
    for node in ast.walk(cls):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            out.add(node.attr)
    return out


def stale_symbols(docs: Iterable[tuple[str, str]], classes: Classes) -> list[str]:
    """`file:line -> Class.member` for each backticked member of a repo class (alone, or called) that the class does not have."""
    return [
        f"{f}:{n} -> {m.group(1)}.{m.group(2)}"
        for f, src in docs
        for n, ln in enumerate(src.splitlines(), 1)
        for m in re.finditer(r"`([A-Z]\w+)\.(\w+)(?:\([^`]*\))?`", ln)
        if m.group(1) in classes.members and classes.lacks(m.group(1), m.group(2))
    ]
