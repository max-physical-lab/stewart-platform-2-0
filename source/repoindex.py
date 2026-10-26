"""The repo files a path, file name, dotted module or import statement names: the lookup `source/affected.py` builds its
edges on. A third-party import is an edge to a pseudo file `pkg:<top-level name>` (PKG), so that a dependency that changed
(source/depchange.py) reaches the test files that import it the way a changed repo file does."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import PurePosixPath

from .closure import _imported

PKG = "pkg:"  # a pseudo path: the third-party package a module imports (its top-level import name)
DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


class Index:
    """Path, file-name and dotted-module lookup over a set of repo files (deleted ones included)."""

    def __init__(self, fileset):
        self.all, self.names = set(fileset), {}
        for f in self.all:
            self.names.setdefault(PurePosixPath(f).name, set()).add(f)
        self.own = {f.split("/")[0].removesuffix(".py") for f in self.all} | set(sys.stdlib_module_names)  # not a dependency

    def module(self, dotted: str) -> set[str]:
        base = dotted.replace(".", "/")
        return {c for c in (base + ".py", base + "/__init__.py") if c in self.all}

    def string(self, s: str) -> set[str]:
        """The repo files a string constant names."""
        s = s.strip().removeprefix("./")
        if not s or len(s) > 300 or "\n" in s:
            return set()
        if s in self.all:
            return {s}
        name = PurePosixPath(s).name
        if "." in name and not name.startswith(".") and " " not in name:
            if hit := self.names.get(name, set()):
                return hit
        return self.module(s) if DOTTED.fullmatch(s) else set()

    def imports(self, f: str, tree: ast.Module) -> set[str]:
        """closure._direct's resolution, against this index (a deleted module still resolves), and the third-party
        packages it imports (`PKG` + top-level name)."""
        pkg, out = PurePosixPath(f).parent, set()
        for node in _imported(tree):
            if isinstance(node, ast.ImportFrom):
                base = pkg
                for _ in range(node.level - 1):
                    base = base.parent
                mod = ".".join([*(base.parts if node.level else ()), *(node.module or "").split(".")]).strip(".")
                names = [mod] + [f"{mod}.{a.name}" for a in node.names]
            else:
                names = [a.name for a in node.names]
            for m in names:
                out |= self.module(m)
            if not getattr(node, "level", 0):
                out |= {PKG + top for m in names if (top := m.split(".")[0]) not in self.own}
        return out
