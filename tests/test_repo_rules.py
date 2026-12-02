"""CLAUDE.md's iron rules 2 and 6 as tests: they had no check, and files went over.

2. Every .py/.js/.mjs/.c/.h/.sh file is at most 500 lines (split by responsibility, never a class into mixins to fit).
6. The agent page (web/index.html, web/main.js) takes no input, nor do the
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

from tests.cite_guard import CODE_SUFFIXES, Index, stale_in

ROOT = Path(__file__).resolve().parent.parent
MAX_LINES = 500  # was 300 until 2026-11-30: 82 files sat at 250–300 and classes were cut into mixins to fit
SELECTED_BY = ("*.py", "*.js", "*.mjs", "*.c", "*.h", "*.md", "web/*", "hwc-dependency")  # the whole repo: source/affected.py selects this for any of them; a new hwc pin too (rule 6 reads hwc's web modules)

# file -> its lines now. Debt, not a licence: split them (pure moves) and delete the entry.
# Exact: the test fails when a file grew, shrank (set the number) or is back under the limit (drop it).
OVER: dict[str, int] = {}


def hwc_web() -> Path:
    """hwc's browser modules, resolved as every consumer does (`hwc path web`: lint.sh's .hwc-web link, the node resolver)."""
    out = subprocess.run([str(Path(sys.executable).parent / "hwc"), "path", "web"], capture_output=True, text=True, check=True).stdout
    return Path(out.strip())


def tracked(*suffixes: str) -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if f.endswith(suffixes) and (ROOT / f).is_file()]


def lines(path: str) -> int:
    return len((ROOT / path).read_bytes().splitlines())  # bytes: only \n and \r end a line (not form feeds, not U+2028)


def test_files_are_at_most_500_lines() -> None:
    suffixes = (".py", ".js", ".mjs", ".c", ".h", ".sh")  # .c/.h: firmware/g474 (core, src, include, test); .sh: tools/, deploy/
    files = tracked(*suffixes)
    assert {s for f in files for s in suffixes if f.endswith(s)} == set(suffixes), "git ls-files found no file of some kind"
    over = {f: n for f in files if (n := lines(f)) > MAX_LINES}
    new = {f: n for f, n in over.items() if f not in OVER}
    assert not new, f"over {MAX_LINES} lines (split the module): {new}"
    fixed = sorted(set(OVER) - set(over))
    assert not fixed, f"back under {MAX_LINES} (or gone): drop from OVER: {fixed}"
    moved = {f: (OVER[f], n) for f, n in over.items() if n != OVER[f]}
    assert not moved, f"allow-listed files changed size (was, now): set OVER, or split them: {moved}"


# Mixins sharing hidden state are how classes got cut to fit (rule 2). Allow-list of today's remaining ones; the ratchet only shrinks.
KNOWN_MIXINS: dict[str, str] = {}


def _base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _base_name(node.value)
    return None


def test_no_new_mixin_classes() -> None:
    """A class with two or more first-party bases, or a first-party base named *Mixin, is a mixin: the ratchet fails on a new one
    and on an allow-listed one that is gone."""
    files = tracked(".py")
    trees = {f: ast.parse((ROOT / f).read_text(encoding="utf-8"), filename=f) for f in files}
    defined = {n.name for t in trees.values() for n in ast.walk(t) if isinstance(n, ast.ClassDef)}
    found: dict[str, str] = {}
    for f, tree in trees.items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            first_party = [b for b in map(_base_name, node.bases) if b in defined]  # first-party: defined in this repo (stdlib/third-party bases never are)
            if len(first_party) >= 2 or any(b.endswith("Mixin") for b in first_party):
                found[node.name] = f
    new = {c: f for c, f in found.items() if c not in KNOWN_MIXINS}
    assert not new, f"new mixin classes (compose instead: a collaborator passed in, or one class): {new}"
    gone = sorted(set(KNOWN_MIXINS) - set(found))
    assert not gone, f"no longer a mixin (or moved): drop from KNOWN_MIXINS: {gone}"
    moved = {c: (KNOWN_MIXINS[c], found[c]) for c in found if c in KNOWN_MIXINS and found[c] != KNOWN_MIXINS[c]}
    assert not moved, f"allow-listed mixin moved (was, now): fix KNOWN_MIXINS: {moved}"


# Agent page: every operation goes through window.twin or the URL, so it has no input at all.
AGENT_PAGE = ("web/index.html", "web/main.js")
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
    """web/index.html and web/main.js: no OrbitControls, button, input, listener, handler."""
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
    assert {"web/shared/boot.js", "web/shared/rig.js", "web/shared/ball.js", "web/shared/kin/placement.js"} <= set(shared)
    # hwc's top-level operator/, replay/ and ui/ (the kit: its inputs) are its input-taking pages, as hwc's own test_repo_rules
    # lists them (PAGE_DIRS); only those top-level directories are exempt. Nothing reached from the agent page may be the kit:
    # tests/web_reach.test.mjs follows the import graph for that.
    theirs = [p for p in web.rglob("*.js") if p.name != "agent.js" and p.relative_to(web).parts[0] not in {"operator", "replay", "ui"}]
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
    main = subprocess.run(["git", "show", "origin/main:pyproject.toml"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    main_sources = tomllib.loads(main).get("tool", {}).get("uv", {}).get("sources", {})
    assert "hwc" in main_sources and "path" not in main_sources["hwc"], f"hwc is a path source on origin/main: pin a git rev ({main_sources.get('hwc')})"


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
    text += "const e = await import('./e.js'); <script type=\"module\" src=\"/f.js\"></script>; import * as T from 'three';"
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
        if f.startswith("web/") and any(imported(f, spec) == PLATFORM for spec in IMPORT.findall((ROOT / f).read_text())):
            users.add(f)
    assert not users, f"{sorted(users)} import kin/platform.js: pages do not run IK"


def resolve_import(importer: Path, spec: str, hwc: Path) -> Path | None:
    """`imported`, plus the pages' importmap entry "hwc/" -> hwc's web modules (`hwc path web`); None for three and URLs."""
    if spec.startswith(("hwc/", "/hwc/")):
        return hwc / spec.split("hwc/", 1)[1]
    return imported(str(importer), spec)


def agent_page_closure(hwc: Path) -> set[Path]:
    """Every file the agent page loads, transitively (web/index.html -> script src and ES imports, `hwc/…` through hwc's web)."""
    seen: set[Path] = set()
    todo = [(ROOT / "web/index.html").resolve()]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        assert f.is_file(), f"the agent page's closure names {f}, which is not a file (a resolver gap, or a broken import)"
        seen.add(f)
        if f.suffix in (".js", ".mjs", ".html"):
            todo.extend(t for spec in IMPORT.findall(f.read_text()) if (t := resolve_import(f, spec, hwc)) is not None)
    return seen


def input_taking_page(f: Path, hwc: Path) -> str | None:
    """Which page's own directory a file is in: this machine's web/control, web/replay; hwc's operator/, replay/."""
    for name, root in (("web/control", ROOT / "web/control"), ("web/replay", ROOT / "web/replay"),
                       ("hwc operator/", hwc / "operator"), ("hwc replay/", hwc / "replay")):
        if f.is_relative_to(root):
            return name
    return None


def test_agent_page_loads_no_other_pages_module() -> None:
    """Rule 6 by import closure: the agent page (read-only) must not reach, even through a shared module, a file of the
    operator's or the replay page (here web/control, web/replay; hwc's operator/, replay/): takes_input only reads the files
    it is given, this finds which files the agent page loads."""
    hwc = hwc_web()
    assert input_taking_page(ROOT / "web/control/x.js", hwc) == "web/control" and input_taking_page(hwc / "replay/page.js", hwc) == "hwc replay/"
    assert input_taking_page(hwc / "operator/a.js", hwc) == "hwc operator/" and input_taking_page(hwc / "agent.js", hwc) is None
    closure = agent_page_closure(hwc)
    assert {hwc / "agent.js", hwc / "shared/boot.js", ROOT / "web/main.js", ROOT / "web/shared/boot.js"} <= closure
    reached = {str(f): page for f in sorted(closure) if (page := input_taking_page(f, hwc))}
    assert not reached, f"the agent page loads another page's modules (move the shared part out of them): {reached}"


SEARCH_NUMBER = re.compile(r"\bSEARCH`?\s+\d")  # a doc quoting the motion space's search version by its number


def test_docs_name_the_search_constant_not_its_number() -> None:
    """The docs name space/space.py's SEARCH and do not quote its value, which a bump would leave stale. docs/process is a
    dated log whose captions record the version of each screenshot, so it keeps its numbers."""
    quoted = {f: SEARCH_NUMBER.findall((ROOT / f).read_text(encoding="utf-8")) for f in tracked(".md") if not f.startswith("docs/process/")}
    assert not {f: v for f, v in quoted.items() if v}, "quote the constant instead (space/space.py SEARCH): " + str(
        {f: v for f, v in quoted.items() if v})


def test_every_measured_test_file_exists() -> None:
    """tools/test-gb.txt (the lane's per-file memory charge, tools/test-changed.sh) names only test files that exist: a
    deleted file's row charges nothing and hides that its successor was never measured (12-01: 5 of its 6 rows were gone)."""
    rows = [ln.split() for ln in (ROOT / "tools" / "test-gb.txt").read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    assert rows and not [r[0] for r in rows if not (ROOT / r[0]).is_file()]


GATE_SH = ROOT / "tools/test-changed.sh"


def test_the_push_gate_fails_on_the_c_unit_result() -> None:
    """tools/test-changed.sh runs the G474 C unit tests when `source.affected --c-units` selects them, and its exit code (not a
    skip) decides the gate: an error (2) fails it. Removing the block or its clause in the final test fails no other check."""
    text = GATE_SH.read_text()
    assert "source.affected --c-units" in text
    assert "make -s -C firmware/g474 test" in text
    assert "cu=$sel" in text  # an error from the selection fails the gate
    assert re.search(r"\[ \$py -eq 0 \] && \[ \$nd -eq 0 \] && \[ \$cu -eq 0 \] \|\| exit 1", text), "the final gate lacks $cu"


POOL_OWNER = "core/procpool.py"  # the only module that builds a process pool: spawn, and its workers end with their parent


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


def test_process_pools_are_built_only_in_the_owner() -> None:
    """core/procpool.py pool() is the one constructor: it fixes the spawn context and makes workers die with their parent.
    A pool built anywhere else lacks both (the 19 orphans of 2026-10-21)."""
    built: dict[str, list[int]] = {}
    for f in tracked(".py"):
        for node in ast.walk(ast.parse((ROOT / f).read_text(), f)):
            if isinstance(node, ast.Call) and builds_a_process_pool(node):
                built.setdefault(f, []).append(node.lineno)
    assert POOL_OWNER in built, "the owner constructs no pool: the detector sees nothing"
    elsewhere = {f: ls for f, ls in built.items() if f != POOL_OWNER}
    assert not elsewhere, f"build pools with core.procpool.pool(n, initializer=...): {elsewhere}"


def test_no_test_skips_on_a_missing_package() -> None:
    """A test never skips on importorskip: every package pyproject declares is required, and a skip would make the test that
    needs it vanish silently. A missing one fails its tests (test_owner.py imports serial directly)."""
    hits = [f for f in tracked(".py") if f.startswith("tests/") and any(
        isinstance(n, ast.Attribute) and n.attr == "importorskip" or isinstance(n, ast.Name) and n.id == "importorskip"
        for n in ast.walk(ast.parse((ROOT / f).read_text())))]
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
                parts = [re.escape(re.sub(r"[^A-Za-z0-9_.-]+", "_", v.value)) if isinstance(v, ast.Constant) and isinstance(v.value, str) else ".+"
                         for v in a.values]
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


def test_code_comments_cite_existing_files() -> None:
    """A comment or docstring that names a file names one the reader can open (audit-3 duplication:7). Repoint the cite to the
    file's repo path, or drop the path if the file is gone. `hwc/...` and bare hwc names resolve in the installed hwc, which
    must be the rev uv.lock pins: the check then gives the same answer on every machine."""
    installed, locked = installed_hwc_rev(), locked_hwc_rev()
    assert installed == locked, f"the venv's hwc is {installed or 'unknown'}, uv.lock pins {locked}: run `uv sync`"
    sources = [(f, (ROOT / f).read_text(encoding="utf-8")) for f in tracked(*CODE_SUFFIXES)]
    bad = stale_in(sources, cite_index())
    assert not bad, f"comments cite files that do not exist (repoint to the repo path, or drop the path): {bad}"


def test_the_cite_guard_sees_each_form() -> None:
    """The cite guard's own cases, planted here (not in production files): each form it must flag, and each it must let through."""
    index = Index(tracked=["tests/x.py", "tests/sub/x.py", "web/control/cmd.js"],
                  hwc=["hwc/web/shared/busy.js", "hwc/web/shared/batch.js", "hwc/web/look/busy.js"])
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


# Hand-written session stubs per tests/ file (a SimpleNamespace with a `runner`, or a value assigned to `.session` that is not session_stub):
# each one is a fake of host/served/realsession.py's Session that can drift from it (#171, #172: a missing `runner` failed three tests and
# hid a real demote check). Exact, like OVER: a new one fails (build it with tests/livestub.py session_stub), a fixed one fails until the
# number drops here too. Debt: migrate these to session_stub and delete the entries.
SESSION_STUBS: dict[str, int] = {"readiness_fixtures.py": 1, "test_caltrim.py": 2, "test_calwrites.py": 1, "test_certify_warm.py": 1,
    "test_certify_watch.py": 2, "test_crank_install_choke.py": 2, "test_crank_trim_freeze.py": 1, "test_crankrig_engine.py": 1,
    "test_follow_verb_path.py": 3, "test_follow_window.py": 3, "test_gate_rows.py": 2, "test_handler_registry.py": 1,
    "test_hold_finish_thread.py": 4, "test_holdtap.py": 3, "test_modectx.py": 2, "test_modegate_reads.py": 1,
    "test_platform_stop_lock.py": 1, "test_power_dispatch.py": 1, "test_readiness_push.py": 6, "test_readiness_push_faults.py": 2,
    "test_real_stop_epoch.py": 2, "test_real_stop_modes.py": 1, "test_real_stream.py": 1, "test_realwall.py": 1, "test_relink_swap.py": 3,
    "test_script_verb.py": 1, "test_shadow_feed.py": 1, "test_stop_admission_latency.py": 2, "test_stop_install_window.py": 1,
    "test_stop_never_lost.py": 3, "test_stop_trim_freeze.py": 8, "test_stream_verb.py": 1, "test_trial_finish.py": 2,
    "test_vision_stream_guard.py": 2, "test_visiontrim.py": 1}


def _hand_written_session_stubs(tree: ast.AST) -> int:
    def callee(f: ast.expr) -> str:
        return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""

    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and callee(node.func) == "SimpleNamespace" and any(k.arg == "runner" for k in node.keywords):
            n += 1
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Attribute) and t.attr == "session" for t in node.targets):
            value = node.value
            if isinstance(value, ast.Call) and callee(value.func) == "cast" and len(value.args) == 2:
                value = value.args[1]  # (cast(Any, X) is X)
            if isinstance(value, ast.Call) and callee(value.func) != "session_stub":
                n += 1
    return n


def test_no_new_hand_written_session_stubs() -> None:
    """A test's session fake is built by tests/livestub.py session_stub (the served Session's teardown surface), or it is on the ratchet."""
    counts = {}
    for p in sorted((ROOT / "tests").glob("*.py")):
        n = _hand_written_session_stubs(ast.parse(p.read_text(encoding="utf-8"), filename=str(p)))
        if n:
            counts[p.name] = n
    grew = {f: (SESSION_STUBS.get(f, 0), n) for f, n in counts.items() if n > SESSION_STUBS.get(f, 0)}
    assert not grew, f"new hand-written session stubs (use tests/livestub.py session_stub), (ratchet, now): {grew}"
    shrank = {f: (n, counts.get(f, 0)) for f, n in SESSION_STUBS.items() if counts.get(f, 0) != n}
    assert not shrank, f"the count moved (set SESSION_STUBS to the real number): {shrank}"


def test_session_stub_has_the_teardown_surface_the_served_session_reads() -> None:
    """session_stub carries what the teardown reads of a Session: the runner (its lock, failed, mark, since), the log, the machine and the host."""
    from tests.livestub import session_stub

    s = session_stub()
    assert s.runner.failed is None and hasattr(s.runner.lock, "__enter__") and callable(s.runner.since) and callable(s.runner.mark)
    assert callable(s.log.add) and hasattr(s, "machine") and s.host is None
