"""web/control is built from the ui kit (hwc/ui, re-exported by web/control/ui.js): a hand-made control drifts from the kit's state
(aria-pressed, the lock's reason, retitle). CLAUDE.md is silent; docs/architecture.md names this rule.

The scan reads web/control/**/*.js with its comments blanked (// and /* */; string and template literals are kept, so an innerHTML
string still counts). Each forbidden form is a kind; a hit names its kit replacement. A file is allow-listed per (file, kind), with a
reason: every other kind still applies to that file.

Known limit: a dynamic tag (el(kind, ...) with kind a variable) cannot be seen; the scan reads literal tags only.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTROL = ROOT / "web" / "control"
PANELS_FILE = "web/control/panels/drives.js"  # a file of the non-recursive panels/ folder: the scan must reach it (rglob, not glob)

# (kind, pattern, replacement). The kind is the allow-list key.
RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("button", re.compile(r"""\b(?:el|make)\(\s*['"`]button['"`]"""),
     "a hand-made button: button(label, onClick, {...}) from ui.js (a pressed one: toggle())"),
    ("input", re.compile(r"""\b(?:el|make)\(\s*['"`]input['"`]"""),
     "a hand-made input: the kit's fields and slider (textField, numberField, slider, checkbox from ui.js)"),
    ("select", re.compile(r"""\b(?:el|make)\(\s*['"`]select['"`]"""), "a hand-made select: select(...) from ui.js (fields.js)"),
    ("new Option", re.compile(r"\bnew\s+Option\s*\("), "an option by hand: the kit's select(...) or seg(...) from ui.js"),
    ("createElement", re.compile(r"\bcreateElement(?:NS)?\b"), "a DOM node by hand: el(tag, attrs, ...children) from ui.js (an icon's markup: svgFrom)"),
    ("innerHTML", re.compile(r"""\binnerHTML\s*\+?=\s*[^;]*?<(?:button|input|select)\b"""),
     "a control as markup: el(...) from ui.js (an icon's markup: svgFrom)"),
    ("toFixed", re.compile(r"\btoFixed\b"), "number text by toFixed: num(v, digits), round(v, d) or sig(v, n) from ui.js (format.js)"),
    ("toPrecision", re.compile(r"\btoPrecision\b"), "significant digits by toPrecision: sig(v, n) from ui.js (format.js)"),
    ("number format", re.compile(r"\btoLocaleString\b|\bIntl\.NumberFormat\b"),
     "locale number text by hand: num(v, digits), int(v) or sig(v, n) from ui.js (format.js)"),
    ("on-class", re.compile(r"""\bclassList\.(?:add|remove|toggle)\(\s*['"]on['"]"""),
     "a state as the class .on: aria-pressed / aria-checked / aria-expanded (toggle(), seg())"),
    ("setAttribute", re.compile(r"""\bsetAttribute\(\s*['"](?:disabled|title)['"]"""),
     "a control's disabled or title by attribute: lockNode(ctrl, why) / retitle(node, title) from ui.js"),
    ("attr key", re.compile(r"\b(?:el|make)\([^)]*\{[^}]*\b(?:disabled|title)\s*:"),
     "disabled or title in el()'s attributes: a kit control takes button(..., {title}) / lockNode / retitle; a text node keeps it as an allow-listed title"),
    ("disabled write", re.compile(r"\.disabled\s*=(?!=)"), "a direct disabled write: lockNode(ctrl, why) from ui.js (lockNode(ctrl, null) unlocks)"),
    # document.title is the page's title; (?<![\w.]) keeps subdocument.title and win.document.title out of the exemption
    ("title write", re.compile(r"(?<!(?<![\w.])document)\.title\s*=(?!=)"),
     "a direct title write: retitle(node, title) from ui.js (a locked control keeps its reason)"),
)
KINDS = tuple(k for k, _, _ in RULES)


def blank_comments(text: str) -> str:
    """The text with its // and /* */ comments blanked to spaces (newlines kept: line numbers hold). String and template literals
    are kept whole, so a '//' or a '.toFixed(' inside a string is still text the rules see."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def control_hits(text: str) -> list[tuple[int, str, str, str]]:
    """(line, kind, the matched text, the replacement) for each forbidden form in text (comments not scanned), by line."""
    code = blank_comments(text)
    return sorted((code.count("\n", 0, m.start()) + 1, kind, m.group(0), fix) for kind, rx, fix in RULES for m in rx.finditer(code))


# web/control file -> {kind: why it stays}. A kind is allowed in that file only; every other kind still applies to it. Each entry must
# still hold a hit of its kind (the ratchet below), and each reason is a real one (40+ characters).
CONTROL_ALLOW: dict[str, dict[str, str]] = {
    "web/control/hubswitch.js": {"title write": "the hub switch's <a>: a link, not a kit control (retitle takes a Lockable); its title is the hub's state"},
    "web/control/console.js": {"title write": "the TIME row's div and the status line: text nodes, not kit controls; the status title is its own text"},
    "web/control/inspect.js": {
        "title write": "the heat legend: a div, not a kit control; its title is the heat facets summary",
        "attr key": "the item's <li> in the look-at list: a list row, not a kit control; its title says what the row does",
    },
    "web/control/power.js": {
        "title write": "the power word and say line: text nodes, not kit controls; their titles are the card's sentence",
        "attr key": "the per-leg drive cells and dots: spans and <i>s, not kit controls; each title names its leg's drive state",
    },
    "web/control/bench/gauge.js": {"title write": "the Z gauge's box: a div, not a kit control; its title is the motion space's range"},
    "web/control/panels/now.js": {"title write": "the Now panel's word, say, detail and alarm: text nodes, not kit controls; told() keeps title equal to text"},
    "web/control/viewcube.js": {"attr key": "the view cube's 3x3 cells: divs drawn by the cube, not kit controls; each title names its face cell"},
    "web/control/machinepill.js": {"attr key": "the machine badge: a span in the top bar, not a kit control; its title says which machine this page commands"},
    "web/control/lease.js": {"attr key": "the lease word: a span, not a kit control; its title says who may drive the machine (the lease chip's own text)"},
    "web/control/win/phone.js": {"attr key": "the sheet's grabber: a drag handle the kit has no element for; its title is the gesture's hint"},
    "web/control/win/desk.js": {
        "attr key": "the window's grip: a drag handle the kit has no element for; its title is the drag and snap gesture",
        "on-class": "the toast's visible state is hwc's desk.css .toast.on (look, pinned); renaming it needs an hwc change and a pin bump first",
    },
    "web/control/calibrate/legs.js": {"attr key": "the Run current label: a text wrapper around the kit's field, not a control; its title is the drives' current"},
    "web/control/calibrate/history.js": {
        "attr key": "the reason span of a history row: text, not a control; its title is the full reason",
        "on-class": "the picked history row's highlight: a list row, not a kit control (the page's own .cal-hist li.on style, calibrate.css)",
    },
}


def control_violations(sources: dict[str, str], allow: dict[str, dict[str, str]]) -> list[str]:
    """Every hit not allowed for its (file, kind)."""
    return [f"{f}:{n}: [{kind}] {hit!r}: {fix}"
            for f, text in sources.items() for n, kind, hit, fix in control_hits(text) if kind not in allow.get(f, {})]


def control_sources() -> dict[str, str]:
    return {f.relative_to(ROOT).as_posix(): f.read_text() for f in sorted(CONTROL.rglob("*.js"))}


def test_control_builds_with_the_kit() -> None:
    """web/control builds its controls, text and titles with hwc/ui: no hand-made button, input, select or option, no createElement,
    innerHTML control, toFixed, toPrecision or locale number text, no class .on for a state, no disabled or title set by hand (an
    attribute, an el() key or a direct write): a lock and a retitle know those."""
    sources = control_sources()
    assert sources, "the scan finds no control file"
    assert PANELS_FILE in sources, "the scan misses panels/ (a non-recursive glob would): the rule is not checking the page"
    bad = control_violations(sources, CONTROL_ALLOW)
    assert not bad, "build the control page with the ui kit:\n" + "\n".join(bad)
    stale = sorted((f, k) for f, kinds in CONTROL_ALLOW.items() for k in kinds
                   if f not in sources or not any(kind == k for _, kind, _, _ in control_hits(sources[f])))
    assert not stale, f"allow-listed (file, kind) with no hit left (drop it): {stale}"
    unknown = sorted((f, k) for f, kinds in CONTROL_ALLOW.items() for k in kinds if k not in KINDS)
    assert not unknown, f"an allow-list kind names no rule: {unknown}"
    thin = sorted((f, k) for f, kinds in CONTROL_ALLOW.items() for k, why in kinds.items() if len(why.strip()) < 40)
    assert not thin, f"an allow-list entry needs a real reason (40+ characters): {thin}"


def test_control_rule_catches_each_pattern() -> None:
    """Each forbidden form is a hit of its kind, and its message names the kit replacement."""
    samples = [
        ("el('button', {}, 'Go')", "button", "button("), ('el("button")', "button", "button("), ("make('button', {})", "button", "button("),
        ("el(`button`, {})", "button", "button("),
        ("el('input', {type: 'text'})", "input", "fields"), ("el('select')", "select", "select("),
        ("new Option('a', 'a')", "new Option", "select(...)"),
        ("document.createElement('div')", "createElement", "el(tag"), ("createElementNS(ns, 'g')", "createElement", "el(tag"),
        ("row.innerHTML = '<button>Go</button>'", "innerHTML", "el(...)"),
        ("row.innerHTML = `<input type=\"range\">`", "innerHTML", "el(...)"),
        ("x.toFixed(2)", "toFixed", "num(v, digits)"), ("const f = Number.prototype.toFixed", "toFixed", "num(v, digits)"),
        ("x.toPrecision(3)", "toPrecision", "sig(v, n)"),
        ("n.toLocaleString()", "number format", "num(v, digits)"), ("new Intl.NumberFormat('en').format(v)", "number format", "num(v, digits)"),
        ("n.classList.toggle('on', v)", "on-class", "aria-pressed"), ("n.classList.add('on')", "on-class", "aria-pressed"),
        ("b.setAttribute('disabled', '')", "setAttribute", "lockNode(ctrl, why)"), ("b.setAttribute('title', 'x')", "setAttribute", "retitle(node, title)"),
        ("el('span', { title: 'x' })", "attr key", "retitle"), ("make('span', { disabled: true })", "attr key", "retitle"),
        ("b.disabled = true", "disabled write", "lockNode(ctrl, why)"), ("b.title = 'x'", "title write", "retitle(node, title)"),
    ]
    for text, kind, fix_word in samples:
        hits = control_hits(text)
        assert [h[1] for h in hits] == [kind], f"{text!r}: want one {kind!r} hit, got {hits}"
        assert fix_word in hits[0][3], f"{text!r}: the message names no replacement {fix_word!r}: {hits}"


def test_control_rule_passes_kit_calls_and_document_title() -> None:
    clean = ("const b = button('Go', onGo, {title: 'go'}); toggle({ title: 'x' }); num(v, 2); sig(v, 3); lockNode(b, 'why');"
             " retitle(b, 'x'); if (a.disabled == true) {}; document.title = 'x'; seg({ options: [{ id: 'a', title: 'a' }] });")
    assert control_hits(clean) == [], f"the kit's calls and the document's title are no hits: {control_hits(clean)}"
    assert control_hits("const t = document.title;") == [], "reading document.title is no write"


def test_control_rule_ignores_comments_not_strings() -> None:
    """A comment that names a forbidden form is not code; a string that does is still text the rule sees."""
    assert control_hits("// el('button', {}, 'x') and x.toFixed(2)\n/* createElement('div') */ const a = 1;") == []
    assert control_hits("/**\n * n.toFixed(2)\n */\nfunction f() {}") == []
    assert [h[1] for h in control_hits("const s = 'x.toFixed(2)'; // done")] == ["toFixed"], "a string literal is not a comment"
    assert [h[1] for h in control_hits("const u = 'http://x'; el('button')")] == ["button"], "// inside a string does not hide the code after it"
    assert [h[0] for h in control_hits("/* one\ntwo */\nx.toFixed(1)")] == [3], "line numbers hold across a block comment"


def test_document_title_exemption_is_only_the_document() -> None:
    """(?<![\\w.])document.title: the page's document only. subdocument.title and win.document.title are controls' titles."""
    assert [h[1] for h in control_hits("subdocument.title = 'x'")] == ["title write"]
    assert [h[1] for h in control_hits("win.document.title = 'x'")] == ["title write"]
    assert control_hits("document.title = 'x'") == []


def test_allow_list_is_per_file_and_kind() -> None:
    """An allow-listed (file, kind) passes; the same file's other kinds still fail, and so does another file."""
    text = "el('button', {}, 'x'); b.title = 'y';"
    assert control_violations({"web/control/x.js": text}, {}), "an unlisted file with a hand-made button is a violation"
    allow = {"web/control/x.js": {"title write": "a text node's title: the reason is a real sentence of 40+ characters"}}
    left = control_violations({"web/control/x.js": text}, allow)
    assert len(left) == 1 and "[button]" in left[0], f"the title is allowed, the button is not: {left}"
    assert len(control_violations({"web/control/y.js": "b.title = 'y'"}, allow)) == 1, "the allow-list names a file, not everywhere"
    assert control_violations({"web/control/x.js": "b.title = 'y'"}, allow) == []
