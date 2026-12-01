"""CLAUDE.md's iron rules 2 and 6 as tests: they had no check, and files went over.

2. Every .py/.js/.mjs/.c/.h/.sh file is at most 500 lines (split by responsibility, never a class into mixins to fit).
6. The agent page (web/index.html, web/main.js) takes no input, nor do the
   modules it shares with the other pages; no page runs IK (web/kin/platform.js,
   the slider preview's JS IK, is gone: the pages draw the host's joint vectors).
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import tomllib
from pathlib import Path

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
    other Mac's runs, which ship this checkout and not ../hw-console: main pins a git rev."""
    run = subprocess.run(["git", "branch", "--show-current"], cwd=ROOT, capture_output=True, text=True, check=True)
    sources = tomllib.loads((ROOT / "pyproject.toml").read_text()).get("tool", {}).get("uv", {}).get("sources", {})
    assert "hwc" in sources, "hwc has no [tool.uv.sources] entry: it would resolve from PyPI"
    if run.stdout.strip() == "main":
        assert "path" not in sources["hwc"], f"hwc is a path source on main: pin a git rev ({sources['hwc']})"


# kin/platform.js was the JS IK (deleted by f4a4b87: no IK in the browser); it must stay gone. A module specifier: `from '…'`, `import '…'`, `import('…')`, <script src="…">.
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
    """The JS IK is gone: kin/platform.js does not exist and no page names it. Pages draw the host's joint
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



# The control page is built from the ui kit (hwc/ui, re-exported by web/control/ui.js): a hand-made control drifts from the kit's state
# (aria-pressed, the lock's reason, retitle). Each pattern names its replacement in the message. A file is allow-listed only with a reason.
CONTROL_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"""\b(?:el|make)\(\s*['"]button['"]"""), "a hand-made button: button(label, onClick, {...}) from ui.js (a pressed one: toggle())"),
    (re.compile(r"""\b(?:el|make)\(\s*['"]input['"]"""), "a hand-made input: the kit's fields and slider (textField, numberField, slider, checkbox from ui.js)"),
    (re.compile(r"""\b(?:el|make)\(\s*['"]select['"]"""), "a hand-made select: select(...) from ui.js (fields.js)"),
    (re.compile(r"""createElement\("""), "a DOM node by hand: el(tag, attrs, ...children) from ui.js (an icon's markup: svgFrom)"),
    (re.compile(r"""\.toFixed\("""), "number text by toFixed: num(v, digits), round(v, d) or sig(v, n) from ui.js (format.js)"),
    (re.compile(r"""\.toPrecision\("""), "significant digits by toPrecision: sig(v, n) from ui.js (format.js)"),
    (re.compile(r"""classList\.toggle\(\s*['"]on['"]"""), "a state as the class .on: aria-pressed / aria-checked / aria-expanded (toggle(), seg())"),
    (re.compile(r"""(?<!document)\.disabled\s*=(?!=)"""), "a direct disabled write: lockNode(ctrl, why) from ui.js (lockNode(ctrl, null) unlocks)"),
    (re.compile(r"""(?<!document)\.title\s*=(?!=)"""), "a direct title write: retitle(node, title) from ui.js (a locked control keeps its reason)"),
)
# web/control file -> why its direct .title writes stay. retitle() takes a kit control (its type is Lockable: tsc refuses the rest); these
# are text nodes and a link, so their titles are written as the title property. Each entry must still hold a hit (the ratchet below).
CONTROL_ALLOW: dict[str, str] = {
    "web/control/hubswitch.js": "the hub switch's <a>: a link, not a kit control (retitle takes a Lockable); its title is the hub's state",
    "web/control/console.js": "the TIME row's div and the status line: text nodes, not kit controls; the status title is its own text",
    "web/control/inspect.js": "the heat legend: a div, not a kit control; its title is the heat facets summary",
    "web/control/power.js": "the power word and say line: text nodes, not kit controls; their titles are the card's sentence",
    "web/control/bench/gauge.js": "the Z gauge's box: a div, not a kit control; its title is the motion space's range",
    "web/control/panels/now.js": "the Now panel's word, say, detail and alarm: text nodes, not kit controls; told() keeps title equal to text",
}


def control_hits(text: str) -> list[tuple[int, str, str]]:
    """(line, the matched text, the replacement) for each forbidden pattern in text, by line."""
    return sorted((text.count("\n", 0, m.start()) + 1, m.group(0), fix) for rx, fix in CONTROL_RULES for m in rx.finditer(text))


def control_violations(sources: dict[str, str], allow: dict[str, str]) -> list[str]:
    return [f"{f}:{n}: {hit!r}: {fix}" for f, text in sources.items() if f not in allow for n, hit, fix in control_hits(text)]


def test_control_builds_with_the_kit() -> None:
    """web/control builds its controls, text and titles with hwc/ui: no hand-made button, input or select, no createElement, no
    toFixed or toPrecision, no class .on for a state, no direct .disabled or .title write (a lock and a retitle know those)."""
    sources = {f.relative_to(ROOT).as_posix(): f.read_text() for f in sorted((ROOT / "web" / "control").rglob("*.js"))}
    assert sources, "the scan finds no control file"
    bad = control_violations(sources, CONTROL_ALLOW)
    assert not bad, "build the control page with the ui kit:\n" + "\n".join(bad)
    stale = sorted(f for f in CONTROL_ALLOW if f not in sources or not control_hits(sources[f]))
    assert not stale, f"allow-listed files with no hit left (drop them): {stale}"
    thin = sorted(f for f, why in CONTROL_ALLOW.items() if len(why.strip()) < 40)
    assert not thin, f"an allow-list entry needs a real reason (40+ characters): {thin}"


def test_control_rule_catches_each_pattern() -> None:
    """Each forbidden form is a hit, and its message names the kit replacement."""
    samples = [
        ("el('button', {}, 'Go')", "button("), ('el("button")', "button("), ("make('button', {})", "button("),
        ("el('input', {type: 'text'})", "fields"), ("el('select')", "select("), ("document.createElement('div')", "el(tag"),
        ("createElement('span')", "el(tag"), ("x.toFixed(2)", "num(v, digits)"), ("x.toPrecision(3)", "sig(v, n)"),
        ("n.classList.toggle('on', v)", "aria-pressed"), ("b.disabled = true", "lockNode(ctrl, why)"), ("b.title = 'x'", "retitle(node, title)"),
    ]
    for text, fix_word in samples:
        hits = control_hits(text)
        assert hits, f"no hit for {text!r}"
        assert any(fix_word in fix for _, _, fix in hits), f"{text!r}: the message names no replacement {fix_word!r}: {hits}"


def test_control_rule_passes_kit_calls_document_title_and_allow_listed_files() -> None:
    clean = "const b = button('Go', onGo, {}); toggle(); num(v, 2); sig(v, 3); lockNode(b, 'why'); retitle(b, 'x'); if (a.disabled == true) {}; document.title = 'x';"
    assert control_hits(clean) == [], "the kit's calls and the document's title are no hits"
    assert control_violations({"web/control/x.js": "el('button')"}, {}), "an unlisted file with a hand-made button is a violation"
    assert control_violations({"web/control/x.js": "el('button')"}, {"web/control/x.js": "a reason that says why it stays hand-built"}) == []
