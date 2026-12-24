"""CLAUDE.md's iron rules 2 and 6 as tests: they had no check, and files went over.

2. Large modules ratchet by AST statement count / code lines against tests/module_size_baseline.json: a new or grown
   over-limit module fails (split by responsibility, never a class into mixins to fit), and the baseline only shrinks.
6. The agent page (web/agent.html, web/main.js) takes no input, nor do the
   modules it shares with the other pages; no page runs IK (the slider preview's
   JS IK is gone: the pages draw the host's joint vectors).
"""

from __future__ import annotations

import ast
import importlib.metadata
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from tests.cite_guard import CODE_SUFFIXES, DOC_SUFFIXES, Index, stale_cached, stale_in
from tests.classfacts import class_bodies, class_heads
from tests.helpers import tracked
from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
MAX_PY_STMTS = 400  # ratchet threshold (AST statements, format-invariant); over-limit modules are baselined below
MAX_CODE_LINES = 500  # ratchet threshold for non-Python files (non-blank, non-comment lines)
SIZE_BASELINE = (
    ROOT / "tests" / "module_size_baseline.json"
)  # file -> count, today's over-limit modules; exact, only shrinks
SELECTED_BY = (
    "*.py",
    "*.js",
    "*.mjs",
    "*.c",
    "*.h",
    "*.rs",
    "*.md",
    "web/*",
    "hwc-dependency",
)  # the whole repo: source/affected.py selects this for any of them; a new hwc pin too (rule 6 reads hwc's web modules)


def hwc_web() -> Path:
    """hwc's browser modules, resolved as every consumer does (`hwc path web`: lint.sh's .hwc-web link, the node resolver)."""
    out = subprocess.run(
        [str(Path(sys.executable).parent / "hwc"), "path", "web"], capture_output=True, text=True, check=True
    ).stdout
    return Path(out.strip())


def _module_size(path: str) -> tuple[int, int]:
    """Return (size, threshold) for the size ratchet: AST statements for .py, code lines for other sources."""
    data = (ROOT / path).read_bytes()
    if path.endswith(".py"):
        try:
            return sum(isinstance(n, ast.stmt) for n in ast.walk(ast.parse(data))), MAX_PY_STMTS
        except (SyntaxError, ValueError):
            pass
    code_lines = sum(
        1
        for ln in data.decode(errors="replace").splitlines()
        if (s := ln.strip()) and not s.startswith(("//", "/*", "*", "#"))
    )
    return code_lines, MAX_CODE_LINES


def _size_ratchet(over: dict[str, tuple[int, int]], baseline: dict[str, int]) -> tuple[list[str], list[str], list[str]]:
    """-> (grew, shrank, stale) failure lines, judging over-limit counts (file -> (count, limit)) against the baseline
    (file -> count). Exact, like the getattr/private-reach ratchets: a baselined module below its count must lower its
    entry with the code, and one under the limit (or deleted) must drop it, so the baseline only shrinks."""
    grew, shrank = [], []
    for f, (n, lim) in sorted(over.items()):
        if f not in baseline or n > baseline[f]:
            grew.append(f"{f} ({n}>{lim}, baseline {baseline.get(f, 'none')}): split by responsibility (rule 2)")
        elif n < baseline[f]:
            shrank.append(f"{f} ({n}>{lim}, baseline {baseline[f]}): lower its entry in {SIZE_BASELINE.name} to {n}")
    stale = [
        f"{f} (baseline {baseline[f]}): no longer over the limit (or deleted): remove its entry from {SIZE_BASELINE.name}"
        for f in sorted(baseline)
        if f not in over
    ]
    return grew, shrank, stale


def test_module_sizes_only_shrink() -> None:
    """Rule 2's ratchet: no module is newly over its limit (400 AST statements for .py, 500 code lines otherwise),
    none grows past its baseline count, and a baselined counting that lowered (or a module that dropped under the
    limit, or vanished) fails until its baseline entry follows the code down. Success prints nothing."""
    suffixes = (".py", ".js", ".mjs", ".c", ".h", ".rs", ".sh")
    files = tracked(*suffixes)
    assert {s for f in files for s in suffixes if f.endswith(s)} == set(suffixes), (
        "git ls-files found no file of some kind"
    )
    over = {f: size for f in files if (size := _module_size(f))[0] > size[1]}
    baseline = json.loads(SIZE_BASELINE.read_text())
    grew, shrank, stale = _size_ratchet(over, baseline)
    assert not grew, "large modules (split by responsibility, rule 2; never a class into mixins to fit): " + "; ".join(
        grew
    )
    assert not shrank, "a baselined module shrank (lower its baseline entry with the code): " + "; ".join(shrank)
    assert not stale, "a baseline entry is stale (remove it, the baseline only shrinks): " + "; ".join(stale)


def test_the_size_ratchet_sees_growth_shrink_and_stale(tmp_path: Path) -> None:
    """The ratchet itself, on a temporary module counted the way _module_size counts .py (AST statements): growth and
    a new over-limit module fail naming file, count and limit; a shrink fails until the baseline follows; an exact
    count passes; a baseline entry for a module under the limit (or deleted) is stale."""
    mod = tmp_path / "grown.py"
    mod.write_text("".join(f"x{i} = 0\n" for i in range(MAX_PY_STMTS + 5)))
    n = sum(isinstance(x, ast.stmt) for x in ast.walk(ast.parse(mod.read_bytes())))
    assert n == MAX_PY_STMTS + 5
    over = {"grown.py": (n, MAX_PY_STMTS)}
    grew, shrank, stale = _size_ratchet(over, {"grown.py": n - 3})
    assert (
        grew
        and "grown.py" in grew[0]
        and f"{n}>{MAX_PY_STMTS}" in grew[0]
        and "split by responsibility (rule 2)" in grew[0]
    )
    assert not shrank and not stale
    grew, _, _ = _size_ratchet(over, {})  # newly over the limit, no baseline entry
    assert grew and "split by responsibility (rule 2)" in grew[0]
    assert _size_ratchet(over, {"grown.py": n}) == ([], [], [])
    _, shrank, _ = _size_ratchet(over, {"grown.py": n + 5})
    assert shrank and "lower its entry" in shrank[0]
    _, _, stale = _size_ratchet({}, {"gone.py": n})
    assert stale and "remove its entry" in stale[0]


# Mixins sharing hidden state are how classes got cut to fit (rule 2). Allow-list of today's remaining ones; the ratchet only shrinks.
KNOWN_MIXINS: dict[str, str] = {}


def test_no_new_mixin_classes() -> None:
    """A class with two or more first-party bases, or a first-party base named *Mixin, is a mixin: the ratchet fails on a new one
    and on an allow-listed one that is gone."""
    facts = class_heads(tracked(".py"))
    defined = {c["name"] for cs in facts.values() for c in cs}
    found: dict[str, str] = {}
    for f, cs in facts.items():
        for c in cs:
            first_party = [
                b for b in c["bases"] if b in defined
            ]  # first-party: defined in this repo (stdlib/third-party bases never are)
            if len(first_party) >= 2 or any(b.endswith("Mixin") for b in first_party):
                found[c["name"]] = f
    new = {c: f for c, f in found.items() if c not in KNOWN_MIXINS}
    assert not new, f"new mixin classes (compose instead: a collaborator passed in, or one class): {new}"
    gone = sorted(set(KNOWN_MIXINS) - set(found))
    assert not gone, f"no longer a mixin (or moved): drop from KNOWN_MIXINS: {gone}"
    moved = {c: (KNOWN_MIXINS[c], found[c]) for c in found if c in KNOWN_MIXINS and found[c] != KNOWN_MIXINS[c]}
    assert not moved, f"allow-listed mixin moved (was, now): fix KNOWN_MIXINS: {moved}"


def test_no_first_party_base_reads_what_its_subclass_owns() -> None:
    """Round 19 #220: a first-party base whose methods read `self.<attr>` that it does not define is a mixin in disguise (the subclass owns
    the field): the session's end was one (realend.SessionEnd read RealLive's fields). Such a base is a collaborator object the owner holds
    (`self.end = SessionEnd(self)`), or the attribute moves onto the base. The allow-list is empty; a name here needs a reason."""
    classes = {
        c["name"]: c for f, cs in class_bodies([f for f in tracked(".py") if f.startswith("host/")]).items() for c in cs
    }
    bad: dict[str, list[str]] = {}
    for name, cls in classes.items():
        for base in cls["bases"]:
            if base in classes and base not in KNOWN_SUBCLASS_READERS:
                if classes[base]["has_init"]:
                    continue  # a base that initializes its own state is a base, not a mixin
                missing = sorted(set(classes[base]["reads"]) - set(classes[base]["own"]) - {"__class__"})
                if missing:
                    bad.setdefault(f"{base} (base of {name})", missing)
    assert not bad, (
        f"first-party bases reading attributes their subclass owns (make a collaborator the owner holds): {bad}"
    )


KNOWN_SUBCLASS_READERS: dict[str, str] = {}


# Agent page: every operation goes through window.twin or the URL, so it has no input at all.
AGENT_PAGE = ("web/agent.html", "web/main.js")
MARKUP = ("OrbitControls", "<button", "<input", "<select", "<textarea")
INPUT_EVENT = r"(?:click|dblclick|contextmenu|wheel|input|(?:pointer|mouse|touch|key|drag)\w*)"
LISTENER = re.compile(rf"""addEventListener\(\s*['"]{INPUT_EVENT}['"]""")
HANDLER = re.compile(rf"""(?:\.|\s)on{INPUT_EVENT}\s*=""")  # el.onclick = f, <b onclick="…">


def takes_input(text: str, *, any_listener: bool) -> list[str]:
    """What in the text takes input. any_listener: any addEventListener counts (the agent page has no use
    for one); else only one for an input event (a shared module listens for resize, webglcontextrestored)."""
    found = [w for w in MARKUP if w in text]
    if "addEventListener" in text and (any_listener or LISTENER.search(text)):
        found.append("addEventListener")
    if HANDLER.search(text):
        found.append("on<event>=")
    return found


def test_input_detector_sees_input() -> None:
    """The detector itself, so the two tests below cannot pass by finding nothing."""
    assert takes_input("new OrbitControls(camera, el)", any_listener=False) == ["OrbitControls"]
    assert takes_input('<input type="range">', any_listener=False) == ["<input"]
    assert takes_input('el.addEventListener("pointerdown", f)', any_listener=False) == ["addEventListener"]
    assert takes_input("el.addEventListener( 'wheel', f)", any_listener=False) == ["addEventListener"]
    assert takes_input("el.onclick = f", any_listener=False) == ["on<event>="]
    assert takes_input('<div onkeydown="f()">', any_listener=False) == ["on<event>="]
    assert takes_input("window.addEventListener('resize', f)", any_listener=True) == ["addEventListener"]
    assert takes_input("window.addEventListener('resize', f)", any_listener=False) == []
    assert takes_input("pointer-events: none; status.textContent = a", any_listener=True) == []


def test_agent_page_has_no_input() -> None:
    """web/agent.html and web/main.js: no OrbitControls, button, input, listener, handler."""
    assert set(AGENT_PAGE) <= set(tracked(".html", ".js")), "the agent page moved: update AGENT_PAGE"
    for f in AGENT_PAGE:
        found = takes_input((ROOT / f).read_text(), any_listener=True)
        assert not found, f"{f} takes input ({found}): the agent page stays read-only, UI goes to control/replay"


def test_shared_web_modules_take_no_input() -> None:
    """The modules every page shares add no input handling: this machine's (web/shared/) and hwc's (hwc/web/shared/,
    hwc/web/look/, the pages' importmap "hwc/…", which its own repo tests too); the control and replay pages do, in
    their own directories (here, and in hwc: operator/, replay/)."""
    web = hwc_web()
    shared = [f for f in tracked(".js") if f.startswith(("web/shared/", "web/look/"))]
    assert {"web/shared/boot.js", "web/shared/rig.js", "web/shared/ball.js", "web/shared/kin/placement.js"} <= set(
        shared
    )
    # hwc's top-level operator/, replay/ and ui/ (the kit: its inputs) are its input-taking pages, as hwc's own test_repo_rules
    # lists them (PAGE_DIRS); only those top-level directories are exempt. Nothing reached from the agent page may be the kit:
    # tests/web_reach.test.mjs follows the import graph for that.
    theirs = [
        p
        for p in web.rglob("*.js")
        if p.name != "agent.js" and p.relative_to(web).parts[0] not in {"operator", "replay", "ui"}
    ]
    assert {"viewer.js", "parts.js", "boot.js", "fk.js"} <= {p.name for p in theirs}
    for f, text in [(f, (ROOT / f).read_text()) for f in shared] + [(str(p), p.read_text()) for p in theirs]:
        found = takes_input(text, any_listener=False)
        assert not found, f"{f} is shared with the agent page and takes input ({found}): put it in control/ or replay/"


def test_hwc_agent_page_has_no_input() -> None:
    """hwc's agent page (hwc/web/agent.js: window.twin and the URL are its whole interface) takes no input at all, like
    web/main.js: the same detector, here for the pinned revision."""
    agent = hwc_web() / "agent.js"
    assert agent.is_file(), "hwc's agent page moved: update this test"
    found = takes_input(agent.read_text(), any_listener=True)
    assert not found, f"hwc's agent.js takes input ({found}): the agent page stays read-only, UI goes to control/replay"


def test_hwc_is_a_git_pin_on_main() -> None:
    """A local `path` source for hwc (developing it beside this repo: a branch's) works on one machine and breaks the
    other Mac's runs, which ship this checkout and not ../hw-console: main pins a git rev. What main holds is read from
    origin/main's pyproject.toml, not from the branch name: felix runs in detached worktrees (tools/felix-run.sh), and a
    detached check must not pass by skipping. A push to main is checked by CI on that very commit."""
    sources = tomllib.loads((ROOT / "pyproject.toml").read_text()).get("tool", {}).get("uv", {}).get("sources", {})
    assert "hwc" in sources, "hwc has no [tool.uv.sources] entry: it would resolve from PyPI"
    main = subprocess.run(
        ["git", "show", "origin/main:pyproject.toml"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    main_sources = tomllib.loads(main).get("tool", {}).get("uv", {}).get("sources", {})
    assert "hwc" in main_sources and "path" not in main_sources["hwc"], (
        f"hwc is a path source on origin/main: pin a git rev ({main_sources.get('hwc')})"
    )


# the JS IK (deleted by f4a4b87: no IK in the browser); it must stay gone. A module specifier: `from '…'`, `import '…'`, `import('…')`, <script src="…">.
IMPORT = re.compile(r"""(?:\bfrom\s+|\bimport\s*\(?\s*|\bsrc\s*=\s*)['"]([^'"]+)['"]""")
PLATFORM = ROOT / "web/shared/kin/platform.js"


def imported(importer: str, spec: str) -> Path | None:
    """The file a specifier of the importer names (relative, or absolute from web/, which the server serves
    at its root); None for a bare name (three) or a URL."""
    if spec.startswith("/"):
        return (ROOT / "web" / spec.lstrip("/")).resolve()
    if spec.startswith("."):
        return ((ROOT / importer).parent / spec).resolve()
    return None


def test_import_detector_sees_imports() -> None:
    text = "import a from './a.js';\nimport {\n  b,\n} from \"../b.js\"; import './c.js';\nexport * from './d.js';\n"
    text += (
        "const e = await import('./e.js'); <script type=\"module\" src=\"/f.js\"></script>; import * as T from 'three';"
    )
    assert IMPORT.findall(text) == ["./a.js", "../b.js", "./c.js", "./d.js", "./e.js", "/f.js", "three"]
    assert imported("web/control/x.js", "../shared/kin/platform.js") == PLATFORM
    assert imported("web/x.js", "/shared/kin/platform.js") == PLATFORM
    assert imported("web/x.js", "three") is None
    assert imported("web/x.js", "https://cdn.example/three.js") is None


def test_no_page_runs_ik() -> None:
    """The JS IK is gone: its module does not exist and no page names it. Pages draw the host's joint
    vectors (the frame's q, host.targetJoints, POST /api/place); a ghost's plate is placed from the pose."""
    assert not PLATFORM.exists(), "kin/platform.js is back: pages do not run IK (host/rules/place.py answers)"
    users = set()
    for f in tracked(".js", ".mjs", ".html"):
        if f.startswith("web/") and any(
            imported(f, spec) == PLATFORM for spec in IMPORT.findall((ROOT / f).read_text())
        ):
            users.add(f)
    assert not users, f"{sorted(users)} import kin/platform.js: pages do not run IK"


def resolve_import(importer: Path, spec: str, hwc: Path) -> Path | None:
    """`imported`, plus the pages' importmap entry "hwc/" -> hwc's web modules (`hwc path web`); None for three and URLs."""
    if spec.startswith(("hwc/", "/hwc/")):
        return hwc / spec.split("hwc/", 1)[1]
    return imported(str(importer), spec)


def agent_page_closure(hwc: Path, entry: str = "web/agent.html") -> set[Path]:
    """Every file a page loads, transitively (its HTML -> script src and ES imports, `hwc/…` through hwc's web); the agent page's by default."""
    seen: set[Path] = set()
    todo = [(ROOT / entry).resolve()]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        assert f.is_file(), (
            f"the agent page's closure names {f}, which is not a file (a resolver gap, or a broken import)"
        )
        seen.add(f)
        if f.suffix in (".js", ".mjs", ".html"):
            todo.extend(t for spec in IMPORT.findall(f.read_text()) if (t := resolve_import(f, spec, hwc)) is not None)
    return seen


def input_taking_page(f: Path, hwc: Path) -> str | None:
    """Which page's own directory a file is in: this machine's web/control, web/replay; hwc's operator/, replay/."""
    for name, root in (
        ("web/control", ROOT / "web/control"),
        ("web/replay", ROOT / "web/replay"),
        ("hwc operator/", hwc / "operator"),
        ("hwc replay/", hwc / "replay"),
    ):
        if f.is_relative_to(root):
            return name
    return None


def test_agent_page_loads_no_other_pages_module() -> None:
    """Rule 6 by import closure: the agent page (read-only) must not reach, even through a shared module, a file of the
    operator's or the replay page (here web/control, web/replay; hwc's operator/, replay/): takes_input only reads the files
    it is given, this finds which files the agent page loads."""
    hwc = hwc_web()
    assert (
        input_taking_page(ROOT / "web/control/x.js", hwc) == "web/control"
        and input_taking_page(hwc / "replay/page.js", hwc) == "hwc replay/"
    )
    assert (
        input_taking_page(hwc / "operator/a.js", hwc) == "hwc operator/"
        and input_taking_page(hwc / "agent.js", hwc) is None
    )
    closure = agent_page_closure(hwc)
    assert {hwc / "agent.js", hwc / "shared/boot.js", ROOT / "web/main.js", ROOT / "web/shared/boot.js"} <= closure
    reached = {str(f): page for f in sorted(closure) if (page := input_taking_page(f, hwc))}
    assert not reached, f"the agent page loads another page's modules (move the shared part out of them): {reached}"


SEARCH_NUMBER = re.compile(r"\bSEARCH`?\s+\d")  # a doc quoting the motion space's search version by its number


def test_docs_name_the_search_constant_not_its_number() -> None:
    """The docs name space/space.py's SEARCH and do not quote its value, which a bump would leave stale. docs/process is a
    dated log whose captions record the version of each screenshot, so it keeps its numbers."""
    quoted = {
        f: SEARCH_NUMBER.findall((ROOT / f).read_text(encoding="utf-8"))
        for f in tracked(".md")
        if not f.startswith("docs/process/")
    }
    assert not {f: v for f, v in quoted.items() if v}, "quote the constant instead (space/space.py SEARCH): " + str(
        {f: v for f, v in quoted.items() if v}
    )


def test_every_measured_test_file_exists() -> None:
    """tools/test-gb.txt (the lane's per-file memory charge, tools/test-changed.sh) names only test files that exist: a
    deleted file's row charges nothing and hides that its successor was never measured (12-01: 5 of its 6 rows were gone)."""
    rows = [
        ln.split()
        for ln in (ROOT / "tools" / "test-gb.txt").read_text().splitlines()
        if ln.strip() and not ln.startswith("#")
    ]
    assert rows and not [r[0] for r in rows if not (ROOT / r[0]).is_file()]


GATE_SH = ROOT / "tools/test-changed.sh"


def test_the_push_gate_fails_on_the_c_unit_result() -> None:
    """tools/test-changed.sh runs the G474 C unit tests when `source.affected --c-units` selects them, and its exit code (not a
    skip) decides the gate: an error (2) fails it. Removing the block or its clause in the final test fails no other check."""
    text = GATE_SH.read_text()
    assert "source.affected --c-units" in text
    assert "make -s -C firmware/g474 test" in text
    assert "cu=$sel" in text  # an error from the selection fails the gate
    assert re.search(r"\[ \$py -eq 0 \] && \[ \$nd -eq 0 \] && \[ \$cu -eq 0 \] \|\| exit 1", text), (
        "the final gate lacks $cu"
    )


POOL_OWNER = (
    "core/procpool.py"  # the only module that builds a process pool: spawn, and its workers end with their parent
)


def builds_a_process_pool(call: ast.Call) -> bool:
    """A ProcessPoolExecutor(...) or a multiprocessing pool (mp.Pool, get_context(...).Pool, ctx.Pool)."""
    f = call.func
    if isinstance(f, ast.Name):
        return f.id == "ProcessPoolExecutor"
    if not isinstance(f, ast.Attribute):
        return False
    if f.attr == "ProcessPoolExecutor":
        return True
    if f.attr != "Pool":
        return False
    v = f.value
    if isinstance(v, ast.Name):
        return v.id in {"mp", "multiprocessing", "ctx"}
    return isinstance(v, ast.Call) and getattr(v.func, "attr", getattr(v.func, "id", "")) == "get_context"


def _pool_lines(rel: str, tree: ast.Module) -> list[int]:
    return [
        node.lineno for node in ast.walk(tree) if isinstance(node, ast.Call) and builds_a_process_pool(node)
    ]  # (cached by content: tests/scanfacts.py)


def test_process_pools_are_built_only_in_the_owner() -> None:
    """core/procpool.py pool() is the one constructor: it fixes the spawn context and makes workers die with their parent.
    A pool built anywhere else lacks both (the 19 orphans of 2026-10-21)."""
    built = {f: ls for f, ls in scan(__file__, tracked(".py"), _pool_lines).items() if ls}
    assert POOL_OWNER in built, "the owner constructs no pool: the detector sees nothing"
    elsewhere = {f: ls for f, ls in built.items() if f != POOL_OWNER}
    assert not elsewhere, f"build pools with core.procpool.pool(n, initializer=...): {elsewhere}"


def _importorskips(rel: str, tree: ast.Module) -> bool:
    return any(
        isinstance(n, ast.Attribute) and n.attr == "importorskip" or isinstance(n, ast.Name) and n.id == "importorskip"
        for n in ast.walk(tree)
    )


def test_no_test_skips_on_a_missing_package() -> None:
    """A test never skips on importorskip: every package pyproject declares is required, and a skip would make the test that
    needs it vanish silently. A missing one fails its tests (test_owner.py imports serial directly)."""
    found = scan(__file__, [f for f in tracked(".py") if f.startswith("tests/")], _importorskips)
    hits = [f for f, hit in found.items() if hit]
    assert not hits, f"importorskip hides a missing required package (import it directly): {hits}"


GOLDENS = ROOT / "tests" / "goldens"


def _golden_patterns(tree: ast.Module) -> list[re.Pattern[str]]:
    """The names a module's golden(...) calls record: a literal, or an f-string whose holes match anything (estop_{seed})."""
    pats = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "golden" and n.args:
            a = n.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                parts = [re.escape(re.sub(r"[^A-Za-z0-9_.-]+", "_", a.value))]
            elif isinstance(a, ast.JoinedStr):
                parts = [
                    re.escape(re.sub(r"[^A-Za-z0-9_.-]+", "_", v.value))
                    if isinstance(v, ast.Constant) and isinstance(v.value, str)
                    else ".+"
                    for v in a.values
                ]
            else:
                continue
            pats.append(re.compile("".join(parts)))
    return pats


def test_every_golden_has_a_reader() -> None:
    """Each recorded golden tests/goldens/<platform>/<module>.<name>.json is read by its module: a golden(...) call of that module
    records that name. A record whose test was deleted compares nothing, so it is removed, not kept (12-01: two wire digests)."""
    orphans = []
    for f in sorted(GOLDENS.glob("*/*.json")):
        module, _, rest = f.name.partition(".")
        name = rest.removesuffix(".json")
        src = ROOT / "tests" / f"{module}.py"
        pats = _golden_patterns(ast.parse(src.read_text())) if src.is_file() else []
        if not any(p.fullmatch(name) for p in pats):
            orphans.append(f.relative_to(ROOT).as_posix())
    assert not orphans, f"golden records with no reader (delete them, or restore the test): {orphans}"


def test_pyproject_names_existing_test_files() -> None:
    """pyproject.toml's prose names test files as examples (the golden marker's example): each named file exists, so a reader
    is not sent to a name that was deleted (test_fwsend_pin, 3f31b2b5)."""
    named = set(re.findall(r"\btest_[A-Za-z0-9_]+\.py\b", (ROOT / "pyproject.toml").read_text()))
    missing = sorted(n for n in named if not (ROOT / "tests" / n).is_file())
    assert not missing, f"pyproject.toml names test files that do not exist: {missing}"


ROOM_FOOTAGE_SUFFIXES = (".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v")


def test_room_footage_is_git_ignored_and_untracked() -> None:
    """CLAUDE.md §5: REAL video never enters git (public repo, #1281). Every video suffix is ignored by .gitignore, so a
    recording written next to the code cannot be staged by `git add -A`; and no tracked file carries one."""
    for suffix in ROOM_FOOTAGE_SUFFIXES:
        probe = f"runs/room-capture{suffix}"
        hit = subprocess.run(["git", "check-ignore", "-q", probe], cwd=ROOT, capture_output=True)
        assert hit.returncode == 0, f"{probe} is not git-ignored: add `*{suffix}` to .gitignore"
    footage = tracked(*ROOM_FOOTAGE_SUFFIXES)
    assert not footage, f"room footage is tracked (git rm --cached it, and keep it outside git): {footage}"


def test_readme_map_lists_every_root_entry() -> None:
    """README.md 〈目錄地圖〉 maps one-to-one onto the tracked root entries (`git ls-files | cut -d/ -f1 | sort -u`, a directory written
    with its trailing `/`): every entry has a row, and every row names an entry git tracks."""
    roots = {p.split("/")[0] + ("/" if "/" in p else "") for p in tracked_all()}
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("\n## 目錄地圖\n", 1)[1].split("\n## ", 1)[0]
    rows = {
        name
        for line in section.splitlines()
        if line.startswith("| `")
        for name in re.findall(r"`([^`]+)`", line.split("|")[1])
    }
    missing, stale = sorted(roots - rows), sorted(rows - roots)
    assert not missing and not stale, (
        f"README.md 〈目錄地圖〉: add a row for {missing}, drop the rows for {stale} (not tracked at the root)"
    )


# The comment-citation guard's logic is tests/cite_guard.py; this file holds its tests and the hwc pin it resolves against.
def locked_hwc_rev() -> str:
    """The hwc rev uv.lock pins: the `#sha` of its git source."""
    pkg = next(p for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"] if p["name"] == "hwc")
    rev = re.search(r"#([0-9a-f]{40})$", pkg["source"]["git"])
    assert rev, "uv.lock's hwc source names no 40-digit rev"
    return rev.group(1)


def installed_hwc_rev() -> str:
    """The rev the project venv's hwc was installed from (pip's direct_url JSON of a git install), '' when unknown."""
    direct = importlib.metadata.distribution("hwc").read_text("direct_url.json") or "{}"
    return json.loads(direct).get("vcs_info", {}).get("commit_id", "")


def tracked_all() -> list[str]:
    return subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()


def cite_index() -> Index:
    site = hwc_web().parent.parent  # .../site-packages: hwc/web/... lives here, as hwc/...
    hwc = [p.relative_to(site).as_posix() for p in (site / "hwc").rglob("*") if p.is_file()]
    return Index(tracked_all(), hwc)


def test_comments_and_docs_cite_existing_files() -> None:
    """A comment, docstring or doc that names a file names one the reader can open (audit-3 duplication:7). Repoint the cite to the
    file's repo path, or drop the path if the file is gone. `hwc/...` and bare hwc names resolve in the installed hwc, which
    must be the rev uv.lock pins: the check then gives the same answer on every machine."""
    installed, locked = installed_hwc_rev(), locked_hwc_rev()
    assert installed == locked, f"the venv's hwc is {installed or 'unknown'}, uv.lock pins {locked}: run `uv sync`"
    bad = stale_cached(tracked(*CODE_SUFFIXES, *DOC_SUFFIXES), cite_index())
    assert not bad, f"comments or docs cite files that do not exist (repoint to the repo path, or drop the path): {bad}"


def test_the_cite_guard_sees_each_form() -> None:
    """The cite guard's own cases, planted here (not in production files): each form it must flag, and each it must let through."""
    index = Index(
        tracked=["tests/x.py", "tests/sub/x.py", "web/control/cmd.js"],
        hwc=["hwc/web/shared/busy.js", "hwc/web/shared/batch.js", "hwc/web/look/busy.js"],
    )
    flagged = {
        "repo dir missing": ("tests/x.py", "# see host/served/gone.py\n"),
        "bare name missing": ("tests/x.py", "# the stub.js is the one to copy\n"),
        "bare name in two files": ("tests/x.py", "# busy.js\n"),
        "hwc path missing": ("tests/x.py", "# hwc/web/shared/nope.js\n"),
        "sub-dir path not from the citer": ("tests/sub/x.py", "# host/x.py helper\n"),
    }
    passed = {
        "repo path": ("tests/x.py", "# see tests/sub/x.py\n"),
        "bare name from its own dir": ("web/control/a.js", "// see cmd.js\n"),
        "bare name, one hwc file": ("tests/x.py", "# batch.js\n"),
        "hwc path": ("tests/x.py", "# hwc/web/shared/batch.js\n"),
        "parent-relative": ("tests/sub/x.py", "# ../x.py helper\n"),
        "a URL is not a cite": ("tests/x.py", "# https://example.com/a/b.py\n"),
    }
    for form, case in flagged.items():
        assert stale_in([case], index), form
    for form, case in passed.items():
        assert not stale_in([case], index), form
