"""The pytest files a change can affect (`npm run test:changed [-- <base>] [paths…]`).

A test file depends on every repo file it reaches, transitively, through
  - imports (any depth of the code, as source/closure.py reads them);
  - string constants that name a repo file: a path ("web/shared/kin/placement.js"),
    a file name (ROOT / "web" / "assets" / "rig JSON" holds "rig JSON"), or a
    dotted module ("-m", "design.select") — a subprocess, node, or a data file;
  - the ES imports of a JS file it names (node runs it: the same step);
  - the tests/conftest.py fixtures it names (their own imports and strings);
  - SELECTED_BY = ("glob", …) at a test module's top: a check over the whole
    repo (every *.py) declares what it reads.
The distance is the steps: 0 the test file itself, 1 what it imports or names,
2 what those do, … Every import closure is wide (a camera change reaches 39
test files through the plant, a space/legkin.py change 85), so a merge runs
DEPTH 2: the changed test files, the ones that import or name a changed file,
and the ones that import those (rule 8's "the changed modules' pytest files",
read through the modules that share them: at depth 1 a change to core/units.py
selected 16 of 255 test files, its dependents' breakage waiting for the nightly
run); --depth 1 is the direct set, --depth -1 lists the whole reach.
What changed: `git diff <base>` (the working tree too) + untracked files + the
build products (web/assets, cad/out: gitignored) whose content changed since
the last passing run here (sp2-products JSON (generated in .pytest_cache/)) + paths given.
tests/conftest.py: the tests that take a fixture it changed (source/conftestdiff.py); a hook, an autouse fixture or its
module-level code, every test (and every test when it is named as a path). A deleted file selects where it was imported or named.
pyproject.toml and uv.lock are read for what changed in them (source/depchange.py): a dependency the lock added, removed or
moved reaches the test files that import it (an import of a third-party package is an edge to "pkg:<name>"); lint
and type-check settings, only a small smoke set; pytest's own settings, requires-python and what that module does not know,
every test. Misses to expect (the review after the
merge is the backstop): a dependency no string spells (a computed path).

    uv run python -m source.affected [base | a..b] [paths…] [--depth n] [--why]   # test files
    uv run python -m source.affected --stamp     # the products as tested (tools/test-changed.sh)
    uv run python -m source.affected --heavy <test files>   # exit 0: one loads a machine model (lane); 1: none; 2: an error
    uv run python -m source.affected --c-units [base | a..b] [paths…]   # exit 0: make -C firmware/g474 test runs
    uv run python -m source.affected --state-sha <state>     # the commit a push run's state covers (tests.yml)
    uv run python -m source.affected --carry <state>         # the paths a push run adds to its changed set
    uv run python -m source.affected --record <state> <junit|""> <c-units exit>   # what a push run leaves for the next
The G474 core's C unit tests are not pytest: any change under firmware/g474/ (added, changed, deleted) selects them, and so
does a named tests/conftest.py (the nightly whole suite).
A push run's range starts at the commit its state covers, not at the last green run, so a red streak does not grow the
range: the state carries the test files that failed (junit) and whether the C unit tests failed, and the next run selects
those beside its new commits.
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

from core import durable
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path, PurePosixPath

from .closure import ROOT
from .conftestdiff import changed as conftest_changed
from .depchange import FILES as DEPFILES, SMOKE, impact
from .repoindex import PKG, Index

GLOBAL = ("tests/conftest.py",)  # pyproject.toml and uv.lock: source/depchange.py
PRODUCTS = ("web/assets", "cad/out")
DEPTH = 2  # the changed test files, the ones that import or name a changed file, and the ones that import those (a shared module's dependents)
HEAVY = {"plant/plant.py", "host/rules/dynamics.py", "space/scene.py", "twin/mjcf.py"}  # MuJoCo models, the meshes
C_UNITS = "firmware/g474/"  # the G474 core's C unit tests (make -C firmware/g474 test): every file under it
STAMP = ROOT / ".pytest_cache" / "sp2-products.json"
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)['"](\.{1,2}/[^'"]+)['"]""")
JS = (".js", ".mjs")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def products() -> list[str]:
    return sorted(p.relative_to(ROOT).as_posix() for d in PRODUCTS for p in (ROOT / d).rglob("*") if p.is_file())


@cache
def files() -> frozenset[str]:
    """Every file of this checkout: tracked, untracked (not ignored), and the build products."""
    listed = git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    return frozenset(f for f in listed if (ROOT / f).is_file()) | frozenset(products())


def _strings(tree: ast.AST) -> list[str]:
    """String constants, docstrings and bare string statements left out (prose, not reads)."""
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in prose]


def _text(f: str) -> str | None:
    try:
        return (ROOT / f).read_text()
    except (OSError, UnicodeDecodeError):
        return None  # deleted, or binary


def edges(f: str, ix: Index, tree: ast.Module | None = None) -> set[str]:
    """The repo files f reads directly: imports and named files (.py), ES imports (.js/.mjs). `tree`: f's parse, when the caller has it."""
    text = _text(f)
    if text is None:
        return set()
    if f.endswith(".py"):
        if tree is None:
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


def declared(tree: ast.Module) -> tuple[str, ...]:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SELECTED_BY" for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    return ()


def deps(test: str, tree: ast.Module, ix: Index, fx: dict[str, set[str]], memo: dict[str, set[str]]) -> dict[str, int]:
    """Every repo file `test` reaches -> its distance (the test 0, what it imports or names 1, …;
    a fixture's reads count as the test's own). A third-party package (`PKG` + name) counts as the module that imports it:
    when the package changes, that module did. `tree`: the test's parse."""
    names = _names(tree)
    dist, ring, d = {test: 0}, edges(test, ix, tree).union(*(fx[n] for n in names if n in fx)) - {test}, 1
    while ring:
        for f in ring:
            dist[f] = d
        nxt = set()
        for f in ring:
            if f not in memo:
                memo[f] = edges(f, ix)
            nxt |= memo[f]
        ring, d = nxt - dist.keys(), d + 1
    return {f: d - f.startswith(PKG) for f, d in dist.items()}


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


def versions(base: str, names=DEPFILES) -> tuple[dict[str, str | None], dict[str, str | None]]:
    """The files' texts at the base, and now (the working tree, or the end of `a..b`); None: absent (default: pyproject.toml, uv.lock)."""
    old, _, new = base.partition("..")

    def show(ref: str, f: str) -> str | None:
        r = subprocess.run(["git", "show", f"{ref}:{f}"], cwd=ROOT, capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    return ({f: show(old, f) for f in names}, {f: show(new, f) if new else _text(f) for f in names})


def _global_reach(base: str, now: set[str], gone: set[str], extra, why: bool) -> tuple[bool, set[str]]:
    """-> (every test runs, the conftest fixtures the change reaches): a path named as global, or one removed, runs every
    test; so does a conftest change that is a hook or autouse fixture or module-level code."""
    if hit := set(extra) & set(GLOBAL) or gone & set(GLOBAL):  # named as a path (the nightly whole suite), or removed
        if why:
            print(f"{sorted(hit)}: every test", file=sys.stderr)
        return True, set()
    conf = GLOBAL[0]
    if conf not in now:
        return False, set()
    olds, news = versions(base, (conf,))
    takes = conftest_changed(olds[conf], news[conf])
    if takes is None:
        if why:
            print(f"{conf}: a hook, an autouse fixture or module-level code: every test", file=sys.stderr)
        return True, set()
    if why:
        print(f"{conf}: fixtures {sorted(takes)}", file=sys.stderr)
    return False, takes


def _dep_impact(base: str, touched: set[str], tests: list[str], why: bool) -> tuple[bool, set[str], list[str]]:
    """-> (every test runs, the files the dependency change adds to `touched`, the smoke tests it adds)."""
    change = impact(*versions(base))
    if why:
        print(
            f"{sorted(touched & set(DEPFILES))}: {'every test' if change.everything else sorted(change.packages)}{' + smoke' if change.smoke else ''}",
            file=sys.stderr,
        )
    if change.everything:
        return True, set(), []
    return False, change.touched(files()), [t for t in SMOKE if change.smoke and t in tests]


def _near(t: str, touched: set[str], takes: set[str], ix, fx, memo) -> dict[str, int]:
    """The changed files test `t` is near, with its distance to each (1 for a named glob or a conftest fixture it takes)."""
    tree = ast.parse((ROOT / t).read_text())  # one parse per test: deps, the declared globs and the fixture names all read it
    dist = deps(t, tree, ix, fx, memo)
    near = {f: dist[f] for f in touched if f in dist}
    decl = declared(tree)
    near |= {f: 1 for f in touched for g in decl if fnmatch.fnmatch(f, g)}
    if takes & _names(tree):  # it takes a conftest fixture the change reached (a fixture's own takers: _names reads its args)
        near[GLOBAL[0]] = 1
    return near


def select(base: str, extra=(), depth: int = DEPTH, why: bool = False) -> list[str]:
    """The test files (repo-relative) within `depth` of what the diff from `base` touched (0: the
    changed test files; 1: those that import or name a changed file; … ; 0 > depth: any)."""
    now, gone = changed(base)
    now |= set(extra) | products_changed()
    ix = Index(files() | gone)
    tests = sorted(f for f in files() if re.fullmatch(r"tests/test_[^/]*\.py", f))
    every, takes = _global_reach(base, now, gone, extra, why)
    if every:
        return tests
    touched, fx, memo, out, deeper, smoke = now | gone, fixtures(ix), {}, [], 0, []
    if touched & set(DEPFILES):
        every, added, smoke = _dep_impact(base, touched, tests, why)
        if every:
            return tests
        touched |= added
    for t in tests:
        near = _near(t, touched, takes, ix, fx, memo)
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
        print(f"{len(out)} test files within {depth} of {len(touched)} changed files; {deeper} more deeper", file=sys.stderr)
    return sorted({*out, *smoke})


def failed_files(junit: str) -> set[str] | None:
    """The test files a junit report marks failed or errored. pytest's default junit family (xunit2) has no file attribute:
    a testcase's classname is its dotted module (`tests.test_x.TestA`); a collection error has the file as its name
    (`tests.test_x`). None: a failing testcase names no test module (an internal error), so its file is unknown."""
    out: set[str] = set()
    for case in ET.fromstring(junit).iter("testcase"):
        if case.find("failure") is None and case.find("error") is None:
            continue
        parts = (case.get("classname") or case.get("name") or "").split(".")
        mod = next((i for i, p in enumerate(parts) if p.startswith("test_")), None)
        if mod is None:
            return None
        out.add("/".join(parts[: mod + 1]) + ".py")
    return out


def read_state(path: Path) -> dict:
    """The push gate's state, or {} (none: the run takes the bootstrap range) when it is absent or unreadable."""
    if not path.is_file():
        return {}
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        print(f"affected: the push gate's state {path} is unreadable ({e}): taken as none", file=sys.stderr)
        return {}
    return state if isinstance(state, dict) else {}


def record(path: Path, junit: Path | None, c_units_failed: bool) -> bool:
    """Writes what a push run leaves for the next one: the commit it covered (HEAD), the test files that failed in it,
    and whether its C unit tests failed. `junit` None: pytest selected no file, so none failed. A missing report or an
    unmapped failure writes nothing (False): the state stays where it was, so the next run covers this range again."""
    failed: set[str] = set()
    if junit is not None:
        if not junit.is_file() or (found := failed_files(junit.read_text())) is None:
            return False
        failed = found
    path.parent.mkdir(parents=True, exist_ok=True)
    durable.replace_file(
        path, (json.dumps({"sha": git("rev-parse", "HEAD").strip(), "failed": sorted(failed), "c_units": c_units_failed}, indent=1) + "\n").encode()
    )
    return True


def state_sha(path: Path) -> str:
    return read_state(path).get("sha", "")


def carried(path: Path) -> list[str]:
    """Paths a push run counts as changed beside its range: the test files that failed in the last run (each selected at
    distance 0, so it runs whatever the range holds), and C_UNITS when its C unit tests failed."""
    state = read_state(path)
    return sorted(state.get("failed", [])) + ([C_UNITS] if state.get("c_units") else [])


def heavy(tests: list[str]) -> bool:
    """Whether any of these test files reaches a module that loads a machine model (HEAVY: GBs a process,
    tools/lane.sh) — else they run beside the lane, ~100 MB each. What the pytest process imports, its
    fixtures' too (a file a test only names is read, or run by another process: not counted)."""
    ix = Index(files())
    fx = fixtures(ix)
    for t in tests:
        seen, todo = set(), [t, *(f for n in _names(ast.parse((ROOT / t).read_text())) for f in fx.get(n, ()) if f.endswith(".py"))]
        while todo:
            if (f := todo.pop()) not in seen and (text := _text(f)) is not None:
                seen.add(f)
                todo.extend(ix.imports(f, ast.parse(text)))
        if HEAVY & seen:
            return True
    return False


def c_units(base: str, extra=()) -> bool:
    """Whether `make -C firmware/g474 test` is selected: a file under C_UNITS changed, was added or deleted since `base`,
    or a path in `extra` is tests/conftest.py (named as the nightly whole suite runs every test)."""
    now, gone = changed(base)
    touched = now | gone | set(extra)
    return any(f.startswith(C_UNITS) for f in touched) or bool(set(extra) & set(GLOBAL))


def main(argv: list[str]) -> None:
    if argv == ["--stamp"]:
        return stamp()
    if argv[:1] == ["--heavy"]:  # tri-state for tools/test-changed.sh: 0 a machine model is loaded, 1 none is, 2 an error (the gate fails)
        try:
            picked = heavy(argv[1:])
        except Exception as e:  # noqa: BLE001 printed on stderr; exit 2 makes the gate fail, never reads as light
            print(f"source.affected --heavy: {e}", file=sys.stderr)
            sys.exit(2)
        sys.exit(0 if picked else 1)
    if argv[:1] == ["--state-sha"]:
        print(state_sha(Path(argv[1])))
        return
    if argv[:1] == ["--carry"]:
        print("\n".join(carried(Path(argv[1]))))
        return
    if argv[:1] == ["--record"]:
        path, junit, c = argv[1:4]
        if not record(Path(path), Path(junit) if junit else None, int(c) != 0):
            print(f"source.affected --record: no complete report at {junit!r} (or an unmapped failure): the state stays", file=sys.stderr)
            sys.exit(1)
        return
    p = argparse.ArgumentParser(prog="python -m source.affected")
    p.add_argument("base", nargs="?", help="a ref (diff to the working tree) or a..b; default: merge-base with origin/main")
    p.add_argument("paths", nargs="*", help="files to count as changed too (a rebuilt web/assets/rig.json)")
    p.add_argument("--depth", type=int, default=DEPTH, help=f"how far from a change (default {DEPTH}; -1: any)")
    p.add_argument("--why", action="store_true", help="each file's distance and the change it reaches (stderr)")
    p.add_argument("--c-units", action="store_true", help="exit 0 when the G474 C unit tests are selected (no pytest files)")
    a = p.parse_args(argv)
    if a.c_units:  # tri-state for tools/test-changed.sh: 0 selected, 1 not selected, 2 an error (the gate fails, never skips)
        try:
            base = a.base or git("merge-base", "HEAD", "origin/main").strip()
            picked = c_units(base, a.paths)
        except Exception as e:  # noqa: BLE001 printed on stderr; exit 2 makes the gate fail
            print(f"source.affected --c-units: {e}", file=sys.stderr)
            sys.exit(2)
        sys.exit(0 if picked else 1)
    base = a.base or git("merge-base", "HEAD", "origin/main").strip()
    for t in select(base, a.paths, a.depth, a.why):
        print(t)


if __name__ == "__main__":
    main(sys.argv[1:])
