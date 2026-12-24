"""The page tests (the .mjs files in tests/ that node runs) a change can affect, as source/affected.py says it of the pytest files.

They read the pages by directory, so a change under web/, to the node packages or to the runner reaches all of them. Of everything else one
reaches what it, or a module it imports, spells: a file by its path or name, a directory (all below it), or the start of a path. On
2026-12-25 that held every file outside web/ that node opened for the 173. Misses to expect, as there: a path no string spells, and a
build product (web/assets) whose sources changed and which nobody built again."""

from __future__ import annotations

import posixpath
import re

from .affected import JS_IMPORT, changed, products_changed
from .closure import ROOT

EVERY = re.compile(r"web/.*|package(-lock)?\.json|uv\.lock|\.dependency-cruiser\.cjs|tools/(node-test|test-one)\.sh")
# what follows a quote, up to the next one or the first ${: each string of the file (and what stands between two, which names no file)
STRING = re.compile(r"""(['"`])((?:(?!\1|\$\{)[\w./-])+)(?=\1|(\$\{))""")


def every() -> list[str]:
    return sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("*.test.mjs"))


def sources(test: str) -> set[str]:
    """`test` and the modules outside web/ that it imports."""
    out, todo = set(), [test]
    while todo:
        if (f := todo.pop()) in out or f.startswith("web/") or not (ROOT / f).is_file():
            continue
        out.add(f)
        todo += [
            posixpath.normpath(posixpath.join(posixpath.dirname(f), m))
            for m in JS_IMPORT.findall((ROOT / f).read_text())
        ]
    return out


def spells(file: str, touched: set[str]) -> bool:
    """Whether a string of `file` names one of the files `touched`."""
    for _, s, more in STRING.findall((ROOT / file).read_text()):
        p = posixpath.normpath(posixpath.join(posixpath.dirname(file), s) if s.startswith(".") else s)
        if p == "." or p.startswith(".."):
            continue
        if any(f.startswith(p if more else p + "/") or f == p or f.endswith("/" + p) for f in touched):
            return True
    return False


def reached(base: str) -> list[str]:
    """The page tests that what changed since `base` (or in `a..b`) can reach."""
    now, gone = changed(base)
    touched, tests = now | gone | products_changed(), every()
    if any(EVERY.fullmatch(f) for f in touched):
        return tests
    return [t for t in tests if (of := sources(t)) & touched or any(spells(f, touched) for f in of)]
