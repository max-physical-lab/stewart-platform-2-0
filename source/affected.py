"""The pytest files a change can affect (`npm run test:changed [-- <base>] [paths…]`).

A test file depends on every repo file it reaches, transitively, through
  - imports (any depth of the code, as source/closure.py reads them);
  - string constants that name a repo file: a path ("web/shared/kin/placement.js"),
    a file name (ROOT / "web" / "assets" / "rig.json" holds "rig.json"), or a
    dotted module ("-m", "design.select") — a subprocess, node, or a data file;
  - the ES imports of a JS file it names (node runs it: the same step);
  - the tests/conftest.py fixtures it names (their own imports and strings);
  - SELECTED_BY = ("glob", …) at a test module's top: a check over the whole
    repo (every *.py) declares what it reads.
The distance is the steps: 0 the test file itself, 1 what it imports or names,
2 what those do, … Every import closure is wide (a camera change reaches 39
test files through the plant, a space/kin.py change 85), so a merge runs
DEPTH 1: the changed test files and the ones that import or name a changed
file (rule 8's "the changed modules' pytest files"); --depth -1 lists the whole reach.
What changed: `git diff <base>` (the working tree too) + untracked files + the build products (web/assets,
cad/out: gitignored) whose content changed since the last passing run here (.pytest_cache/sp2-products.json) +
paths given. tests/conftest.py, pyproject.toml and uv.lock reach every test, except a pyproject/lock diff that only
adds the hwc dependency (source/lockdiff.py): it selects SELECTED_BY = ("hwc-dependency",). A deleted file selects
where it was imported or named. Misses (the post-merge review is the backstop): a dependency no string spells.

    uv run python -m source.affected [base | a..b] [paths…] [--depth n] [--why]   # test files
    uv run python -m source.affected --stamp     # the products as tested (tools/test-changed.sh)
    uv run python -m source.affected --heavy <test files>   # exit 0: one loads a machine model (lane)
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import posixpath
import re
import subprocess
import sys
from functools import cache
from pathlib import PurePosixPath

from .closure import ROOT, _imported
from .lockdiff import narrow

GLOBAL = ("tests/conftest.py", "pyproject.toml", "uv.lock")
PRODUCTS = ("web/assets", "cad/out")
DEPTH = 1  # the changed test files and the ones that import or name a changed file
HEAVY = {"balance/plant.py", "host/dynamics.py", "space/scene.py", "twin/mjcf.py"}  # MuJoCo models, the meshes
STAMP = ROOT / ".pytest_cache" / "sp2-products.json"
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)['"](\.{1,2}/[^'"]+)['"]""")
JS = (".js", ".mjs")
DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def products() -> list[str]:
    return sorted(p.relative_to(ROOT).as_posix() for d in PRODUCTS for p in (ROOT / d).rglob("*") if p.is_file())


@cache
def files() -> frozenset[str]:
    """Every file of this checkout: tracked, untracked (not ignored), and the build products."""
    listed = git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    return frozenset(f for f in listed if (ROOT / f).is_file()) | frozenset(products())


class Index:
    """Path, file-name and dotted-module lookup over a set of repo files (deleted ones included)."""

    def __init__(self, fileset):
        self.all, self.names = set(fileset), {}
        for f in self.all:
            self.names.setdefault(PurePosixPath(f).name, set()).add(f)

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
        """closure._direct's resolution, against this index (a deleted module still resolves)."""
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
        return out


def _strings(tree: ast.AST) -> list[str]:
    """String constants, docstrings and bare string statements left out (prose, not reads)."""
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in prose]


def _text(f: str) -> str | None:
    try:
        return (ROOT / f).read_text()
    except (OSError, UnicodeDecodeError):
        return None  # deleted, or binary


def edges(f: str, ix: Index) -> set[str]:
    """The repo files f reads directly: imports and named files (.py), ES imports (.js/.mjs)."""
    text = _text(f)
    if text is None:
        return set()
    if f.endswith(".py"):
        tree = ast.parse(text)
        out = ix.imports(f, tree)
        for s in _strings(tree):
            out |= ix.string(s)
        for js in [g for g in out if g.endswith(JS)]:  # node runs it with all it imports: one step, not a chain
            todo = [js]
            while todo:
                todo.extend(edges(g := todo.pop(), ix) - out)
                out.add(g)
        return out - {f}
    if f.endswith(JS):
        here = PurePosixPath(f).parent
        return {p for m in JS_IMPORT.findall(text) if (p := posixpath.normpath(here / m)) in ix.all}
    return set()


def fixtures(ix: Index) -> dict[str, set[str]]:
    """conftest fixture name -> what its body reads (imports, named files), with the fixtures it takes."""
    tree, reads, takes = ast.parse((ROOT / "tests/conftest.py").read_text()), {}, {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and any("fixture" in ast.unparse(d) for d in node.decorator_list):
            body = ast.Module(body=node.body, type_ignores=[])
            reads[node.name] = ix.imports("tests/conftest.py", body).union(*(ix.string(s) for s in _strings(body)))
            takes[node.name] = [a.arg for a in node.args.args]
    out = {}
    for name in reads:
        seen, todo = set(), [name]
        while todo:
            if (f := todo.pop()) in reads and f not in seen:
                seen.add(f)
                todo.extend(takes[f])
        out[name] = set().union(*(reads[f] for f in seen))
    return out


def _names(tree: ast.Module) -> set[str]:
    """Identifiers a test file could name a fixture by: parameters, and strings (usefixtures)."""
    return {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)} | set(_strings(tree))


def _declared(tree: ast.Module) -> tuple[str, ...]:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "SELECTED_BY" for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    return ()


def deps(test: str, ix: Index, fx: dict[str, set[str]], memo: dict[str, set[str]]) -> dict[str, int]:
    """Every repo file `test` reaches -> its distance (the test 0, what it imports or names 1, …;
    a fixture's reads count as the test's own)."""
    names = _names(ast.parse((ROOT / test).read_text()))
    dist, ring, d = {test: 0}, edges(test, ix).union(*(fx[n] for n in names if n in fx)) - {test}, 1
    while ring:
        for f in ring:
            dist[f] = d
        nxt = set()
        for f in ring:
            if f not in memo:
                memo[f] = edges(f, ix)
            nxt |= memo[f]
        ring, d = nxt - dist.keys(), d + 1
    return dist


def _hash(f: str) -> str:
    return hashlib.sha256((ROOT / f).read_bytes()).hexdigest()


def products_changed() -> set[str]:
    """Build products whose content differs from the last passing run's (no record: none)."""
    if not STAMP.exists():
        return set()
    old, now = json.loads(STAMP.read_text()), products()
    return {f for f in now if old.get(f) != _hash(f)} | (set(old) - set(now))


def stamp() -> None:
    STAMP.parent.mkdir(parents=True, exist_ok=True)
    if not (ignore := STAMP.parent / ".gitignore").exists():
        ignore.write_text("*\n")  # pytest's own, when it made the directory: not an untracked change
    STAMP.write_text(json.dumps({f: _hash(f) for f in products()}, indent=0))


def changed(base: str) -> tuple[set[str], set[str]]:
    """(changed or added files, deleted files) between `base` and the working tree (untracked files
    too), or between two commits (`a..b`: what b brought, read with this tree's tests)."""
    out, gone = set(), set()
    span = base.split("..") if ".." in base else None
    for line in git("diff", "--name-status", "-M", *(span or [base])).splitlines():
        status, *paths = line.split("\t")
        if status[0] == "D":
            gone.add(paths[0])
        elif status[0] == "R":
            gone.add(paths[0])
            out.add(paths[1])
        else:
            out.add(paths[-1])
    return out | (set() if span else set(git("ls-files", "--others", "--exclude-standard").splitlines())), gone


def select(base: str, extra=(), depth: int = DEPTH, why: bool = False) -> list[str]:
    """The test files (repo-relative) within `depth` of what the diff from `base` touched (0: the
    changed test files; 1: those that import or name a changed file; … ; 0 > depth: any)."""
    now, gone = changed(base)
    now |= set(extra) | products_changed()
    now = narrow(ROOT, base, now | gone) - gone  # a lock diff that only adds hwc is no longer global
    ix = Index(files() | gone)
    tests = sorted(f for f in files() if re.fullmatch(r"tests/test_[^/]*\.py", f))
    if hit := (now | gone) & set(GLOBAL):
        if why:
            print(f"{sorted(hit)}: every test", file=sys.stderr)
        return tests
    touched, fx, memo, out, deeper = now | gone, fixtures(ix), {}, [], 0
    for t in tests:
        dist = deps(t, ix, fx, memo)
        near = {f: dist[f] for f in touched if f in dist}
        decl = _declared(ast.parse((ROOT / t).read_text()))
        near |= {f: 1 for f in touched for g in decl if fnmatch.fnmatch(f, g)}
        if not near:
            continue
        d = min(near.values())
        if depth >= 0 and d > depth:
            deeper += 1
            continue
        out.append(t)
        if why:
            print(f"  {d}  {t}  <- {', '.join(sorted(near, key=near.__getitem__)[:3])}", file=sys.stderr)
    if why:
        print(f"{len(out)} test files within {depth} of {len(touched)} changed files; {deeper} more deeper",
              file=sys.stderr)
    return out


def heavy(tests: list[str]) -> bool:
    """Whether any of these test files reaches a module that loads a machine model (HEAVY: GBs a process,
    tools/lane.sh) — else they run beside the lane, ~100 MB each. What the pytest process imports, its
    fixtures' too (a file a test only names is read, or run by another process: not counted)."""
    ix = Index(files())
    fx = fixtures(ix)
    for t in tests:
        seen, todo = set(), [t, *(f for n in _names(ast.parse((ROOT / t).read_text())) for f in fx.get(n, ())
                                   if f.endswith(".py"))]
        while todo:
            if (f := todo.pop()) not in seen and (text := _text(f)) is not None:
                seen.add(f)
                todo.extend(ix.imports(f, ast.parse(text)))
        if HEAVY & seen:
            return True
    return False


def main(argv: list[str]) -> None:
    if argv == ["--stamp"]:
        return stamp()
    if argv[:1] == ["--heavy"]:
        sys.exit(0 if heavy(argv[1:]) else 1)
    p = argparse.ArgumentParser(prog="python -m source.affected")
    p.add_argument("base", nargs="?", help="a ref (diff to the working tree) or a..b; default: merge-base with origin/main")
    p.add_argument("paths", nargs="*", help="files to count as changed too (a rebuilt web/assets/rig.json)")
    p.add_argument("--depth", type=int, default=DEPTH, help=f"how far from a change (default {DEPTH}; -1: any)")
    p.add_argument("--why", action="store_true", help="each file's distance and the change it reaches (stderr)")
    a = p.parse_args(argv)
    base = a.base or git("merge-base", "HEAD", "origin/main").strip()
    for t in select(base, a.paths, a.depth, a.why):
        print(t)


if __name__ == "__main__":
    main(sys.argv[1:])
