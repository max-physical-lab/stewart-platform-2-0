"""CLAUDE.md rule 11: a rewrite is a migration, and each one is docs/parity/<name>.json (schema parity/2).

The file names the old files a migration retires (old_paths), the new files that replace them (new_paths), the switch that picks the old
or the new path, and every measurement, log kind and test of the old code, each mapped to its counterpart (items). The state: open while
the old side runs; done when every item is mapped and proved on the new side; retired when the old side is gone and open items remain,
each citing its fix-forward issue (`issue: N`).

`python -I tools/migration_gate.py <base> <head>` is the lint gate. It runs no tests. At head it checks each file's shape and state. Open:
the switch is still in the code, each old file still in the tree holds its items' old text, and every log kind an old file writes has an
item on that file. A listed old path absent from the tree is done: no error, open or not; the commit that deletes it while an open item
still names it drops that item's parity, so it carries a `Parity-drop` trailer (#1314). Done and retired: the old files and the switch
are gone, and they never come back: a commit that re-adds an old path or the switch text fails, with no trailer to excuse it. Done: every
item is mapped and proved on the new side, and every new path exists. Retired: each open item cites an issue. Either way a mapped test must
exist and, in Python, name the real daemon's spawner (AST: a pre-filter; tools/migration_proof.py checks the run spawned it, #1292). Per commit: old_paths is a monotone set. A path may join at any time if git has had it (one never in
history is a typo), and a path present when it joins is frozen: an open migration's old paths take no added line (a rename's edits count,
a pure move does not). An absent path does not come back. A path leaves the list only with an `Old-path-drop` trailer. An open migration
keeps its items; a terminal one keeps its guard (its items, old paths and switch) and its file. Three trailers are the audited exceptions,
printed as `audit:` lines: `Old-path: <why>` (the open freeze), `Old-path-drop: <why>` (a path leaves old_paths) and `Parity-drop: <why>`
(an item removal from an open migration, an old file deleted under an open item, and any drop from a terminal one). Running the mapped
tests is tools/migration_proof.py. Format:
docs/parity/README.md.
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(
    0, str(ROOT)
)  # `python -I tools/migration_gate.py` puts neither the script's folder nor the cwd on sys.path

from source import closure  # (after the path: one reading of an import, source/closure.py)

PARITY = "docs/parity/"
SCHEMA = "parity/2"
STATES = ("open", "done", "retired")
# A terminal migration's old side is gone: its old_paths and switch keep the old side out, and its items stay as the record.
TERMINAL = ("done", "retired")
KINDS = ("measurement", "log", "test")
STATUSES = ("mapped", "open")
PROVED = ("new", "old")
TOP_KEYS = frozenset({"schema", "owner", "opened", "state", "old_paths", "new_paths", "switch", "items"})
ITEM_KEYS = frozenset({"key", "kind", "status", "proved_on", "old", "new", "test"})
# Optional item keys: `issue` (an open item's fix-forward issue) and `safety` (a boolean: the guard flag the daily report counts).
ITEM_OPTIONAL = frozenset({"issue", "safety"})
# What a Python test must name to prove the new side: RtDaemonProcess spawns sp2-daemon (host/rtclient/conn.py), and RtMachine spawns it
# through RtDaemonProcess (host/rtclient/machine.py). The test's body or parameters must name one. A shared fixture that wraps the daemon
# is listed here too: this list is the only place a proof lives, so a migration file carries no marker of its own.
PROOF_NAMES = frozenset({"RtDaemonProcess", "RtMachine"})
OLD_PATH = re.compile(r"^Old-path:[ \t]*(\S.*?)[ \t]*$", re.M)
PARITY_DROP = re.compile(r"^Parity-drop:[ \t]*(\S.*?)[ \t]*$", re.M)
OLD_PATH_DROP = re.compile(r"^Old-path-drop:[ \t]*(\S.*?)[ \t]*$", re.M)
# The log kinds an old file writes are read from its AST (`written_kinds`), not from its text: a kind with a digit, one chosen by a conditional
# expression and a log held under another name all escaped a `log.add("[a-z_]+"` pattern (#1446). The EventLog an old file writes to is `<x>.log`,
# a name `log`, or a name the file binds to one of those or to `EventLog(...)`; its raw log is `<that>.raw`, or a name bound to it. A log reached
# any other way (a parameter of another name, a container) is not seen: that is review's.
# The raw log's writers (`<log>.raw.<writer>(`, host/base/eventlog.py RawLog), and every log kind each writes: its records, and the `clock` line each
# raw segment opens with (EventLog._anchor, the pair `wall_time` maps the records' link times by, #1067; #1439).
VIA_WRITER: dict[str, tuple[str, ...]] = {
    "down": ("raw.down", "clock"),
    "up": ("raw.up", "clock"),
    "add": ("raw.down", "raw.up", "clock"),
}
# The EventLog's own writers other than `add` (`<log>.<method>(`), and the kind each adds. tests/test_migration_gate.py holds this table and
# VIA_WRITER to host/base/eventlog.py: every kind the event log adds itself is owed by one of them.
VIA_METHOD: dict[str, tuple[str, ...]] = {"calibration": ("calibration",)}
# `EventLog(path, clock, keep, raw, ...)` with a `raw` that is not False opens its raw log's first segment in the constructor, so it writes
# that segment's `clock` line with no raw writer called: `raw` is this positional index, or the keyword.
RAW_ARG = 3


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def _parse(text: str) -> dict[str, Any] | None:
    try:
        value: object = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def specs(cwd: Path, rev: str | None) -> dict[str, dict[str, Any] | None]:
    """Each migration file at rev (None: the working tree), by path; None where the text is not a JSON object."""
    if rev is None:
        folder = cwd / PARITY
        found = sorted(folder.glob("*.json")) if folder.is_dir() else []
        return {str(p.relative_to(cwd)): _parse(p.read_text()) for p in found}
    names = [n for n in git(cwd, "ls-tree", "--name-only", rev, "--", PARITY).splitlines() if n.endswith(".json")]
    return {n: _parse(git(cwd, "show", f"{rev}:{n}")) for n in names}


def _paths_of(spec: dict[str, Any] | None) -> list[str]:
    value = (spec or {}).get("old_paths")
    return [p for p in value if isinstance(p, str)] if isinstance(value, list) else []


def _keys_of(spec: dict[str, Any] | None) -> set[str]:
    items = (spec or {}).get("items")
    if not isinstance(items, list):
        return set()
    return {i["key"] for i in items if isinstance(i, dict) and isinstance(i.get("key"), str)}


def _is_open(spec: dict[str, Any] | None) -> bool:
    return spec is not None and spec.get("state") == "open"


def _terminal(spec: dict[str, Any] | None) -> bool:
    return spec is not None and spec.get("state") in TERMINAL


# -- shape: what a file may say -----------------------------------------------------------------------------------------------------------


def _relative(value: object) -> bool:
    return isinstance(value, str) and bool(value) and not value.startswith("/") and ".." not in Path(value).parts


def _paths_ok(value: object, *, need: bool) -> bool:
    return isinstance(value, list) and all(_relative(p) for p in value) and (bool(value) or not need)


def _side_ok(side: Any) -> bool:
    return (
        isinstance(side, dict)
        and set(side) == {"file", "text"}
        and _relative(side["file"])
        and isinstance(side["text"], str)
        and bool(side["text"])
    )


def _is_date(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _issue_ok(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _item_keys_problem(item: Any) -> str | None:
    if isinstance(item, dict) and ITEM_KEYS <= set(item) <= ITEM_KEYS | ITEM_OPTIONAL:
        return None
    found = set(item) if isinstance(item, dict) else set()
    missing, unknown = sorted(ITEM_KEYS - found), sorted(found - ITEM_KEYS - ITEM_OPTIONAL)
    return f"an item has the keys {sorted(ITEM_KEYS)}, optionally {sorted(ITEM_OPTIONAL)}: missing {missing}, unknown {unknown}"


def _item_fields(item: dict[str, Any], key: str) -> list[str]:
    out: list[str] = []
    if item["kind"] not in KINDS:
        out.append(f"{key}: kind must be one of {KINDS}")
    if item["status"] not in STATUSES:
        out.append(f"{key}: status must be one of {STATUSES}")
    if item["proved_on"] not in PROVED:
        out.append(f"{key}: proved_on must be one of {PROVED}")
    if not _side_ok(item["old"]):
        out.append(f"{key}: old must be {{file, text}}")
    if item["new"] is not None and not _side_ok(item["new"]):
        out.append(f"{key}: new must be null or {{file, text}}")
    if item["test"] is not None and not isinstance(item["test"], str):
        out.append(f"{key}: test must be null or file::name")
    return out


def _item_options(item: dict[str, Any], key: str) -> list[str]:
    out: list[str] = []
    if "issue" in item:
        if item["status"] != "open":
            out.append(f"{key}: issue is kept on an open item only (a mapped item needs no fix-forward issue)")
        if not _issue_ok(item["issue"]):
            out.append(f"{key}: issue must be a positive GitHub issue number")
    if "safety" in item and not isinstance(item["safety"], bool):
        out.append(f"{key}: safety must be true or false")
    return out


def _item_shape(item: Any) -> list[str]:
    problem = _item_keys_problem(item)
    if problem:
        return [problem]
    key = str(item["key"])
    out: list[str] = []
    if not isinstance(item["key"], str) or not item["key"]:
        out.append("an item has no key")
    return out + _item_fields(item, key) + _item_options(item, key)


def _shape(spec: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if set(spec) != TOP_KEYS:
        out.append(f"keys must be exactly {sorted(TOP_KEYS)} (a marker or any other field is refused)")
    if spec.get("schema") != SCHEMA:
        out.append(f"schema must be {SCHEMA!r}")
    if spec.get("state") not in STATES:
        out.append(f"state must be one of {STATES}")
    if not isinstance(spec.get("owner"), str) or not spec.get("owner"):
        out.append("owner must be a non-empty string")
    if not _is_date(spec.get("opened")):
        out.append("opened must be an ISO date (YYYY-MM-DD)")
    if not _paths_ok(spec.get("old_paths"), need=True):
        out.append("old_paths must be a non-empty list of relative file paths")
    if not _paths_ok(spec.get("new_paths"), need=False):
        out.append("new_paths must be a list of relative file paths")
    if not _side_ok(spec.get("switch")):
        out.append("switch must be {file, text}")
    items = spec.get("items")
    if not isinstance(items, list) or not items:
        return out + ["items must be a non-empty list"]
    for item in items:
        out += _item_shape(item)
    return out


# -- state: what the tree must say ----------------------------------------------------------------------------------------------------------


def _side(cwd: Path, side: dict[str, Any], present: bool) -> str | None:
    """The side's text is in its file (present), or is not (absent: a missing file counts as absent)."""
    f = cwd / side["file"]
    found = f.is_file() and side["text"] in f.read_text(errors="replace")
    if present and not found:
        return f"{side['file']} does not contain {side['text']!r}"
    if not present and found:
        return f"{side['file']} still contains {side['text']!r}"
    return None


def _names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """What a test function names in its body and parameters, and the strings in its decorators (a fixture given by name)."""
    found: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
    for deco in fn.decorator_list:
        found |= {n.value for n in ast.walk(deco) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return found


def mapped_problem(cwd: Path, spec: object) -> str | None:
    """Why a mapped test does not prove the new side: it must exist, and a Python test must reach the real daemon. A Rust test proves it
    by its path under rtcore/. Nothing runs here: tools/migration_proof.py runs the tests."""
    if not isinstance(spec, str) or "::" not in spec:
        return f"test {spec!r} must be file::name"
    file, _, name = spec.partition("::")
    path = cwd / file
    if not path.is_file():
        return f"test file {file} does not exist"
    text = path.read_text(errors="replace")
    if file.endswith(".rs"):
        if not file.startswith("rtcore/"):
            return f"{file}: a Rust test proves the new side only under rtcore/"
        if not re.search(rf"^\s*(pub(\(\w+\))?\s+)?(async\s+)?fn {re.escape(name)}\b", text, re.M):
            return f"{file} defines no test {name}"
        return None
    if not file.endswith(".py"):
        return f"{file}: a test is a .py or .rs file"
    try:
        tree = ast.parse(text)
    except SyntaxError as err:
        return f"{file} does not parse: {err.msg}"
    defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    if not defs:
        return f"{file} defines no test {name}"
    if not _names(defs[0]) & PROOF_NAMES:
        return f"{spec} reaches no real daemon: its body and parameters name none of {sorted(PROOF_NAMES)}"
    return None


def _tagged(key: str, *found: str | None) -> list[str]:
    return [f"{key}: {m}" for m in found if m]


def _status_problems(cwd: Path, item: dict[str, Any], key: str) -> list[str]:
    """What the item's status asks of its proof: mapped is proved on the new side by a test; open is proved on the old side, with no test, and
    a planned new side it names comes with the issue that wires it in."""
    if item["status"] == "mapped":
        if item["proved_on"] != "new" or item["new"] is None or item["test"] is None:
            return [f"{key}: mapped needs proved_on 'new', a new side and a test"]
        return _tagged(key, _side(cwd, item["new"], True), mapped_problem(cwd, item["test"]))
    if item["proved_on"] != "old" or item["test"] is not None:
        return [f"{key}: open needs proved_on 'old' and no test"]
    if item["new"] is not None and "issue" not in item:
        return [f"{key}: an open item that names its planned new side needs issue: N (the work that wires it in)"]
    return []


def _item_problems(
    cwd: Path, item: dict[str, Any], state: str, gone: set[str], new_paths: frozenset[str] = frozenset()
) -> list[str]:
    key = item["key"]
    mapped = item["status"] == "mapped"
    out = _status_problems(cwd, item, key)
    if not mapped and state == "done":
        out.append(f"{key}: still open at done")
    if not mapped and state == "retired" and "issue" not in item:
        out.append(f"{key}: still open at retired needs an issue: N (its fix-forward issue)")
    if state not in TERMINAL and item["old"]["file"] in gone:
        return out  # a listed old path absent while open is done: its old text went with it
    if state in TERMINAL and item["old"]["file"] in new_paths and (cwd / item["old"]["file"]).is_file():
        # #1560 ruling: a module that survives the cut and that the daemon path imports is not runner code, so its old text may stay.
        # The proof moves to the item: a mapped test names the Rust path (mapped_problem), an open one cites its issue (above).
        return out
    return out + _tagged(key, _side(cwd, item["old"], state not in TERMINAL))


def _path_problems(cwd: Path, spec: dict[str, Any], state: str) -> list[str]:
    out: list[str] = []
    if state in TERMINAL:
        out += [
            f"{path} still exists (a {state} migration's old_paths are gone)"
            for path in spec["old_paths"]
            if (cwd / path).exists()
        ]
    if state == "done":
        out += [f"{path} is listed in new_paths but missing" for path in spec["new_paths"] if not (cwd / path).exists()]
        if not spec["new_paths"]:
            out.append("a done migration needs new_paths")
    return out


def _covers(spec: dict[str, Any], path: str, kind: str) -> bool:
    """An item on that old file covers a log kind it writes: log:<kind>, or log:<kind>.<file stem> where several old files write the kind."""
    names = {f"log:{kind}", f"log:{kind}.{Path(path).stem}"}
    return any(i["key"] in names and i["old"]["file"] == path for i in spec["items"])


def _kinds_of(arg: ast.expr) -> set[str] | None:
    """The kinds a kind argument can be: a string constant, or each arm of a conditional of them; None when the gate cannot read it."""
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return {arg.value}
    if isinstance(arg, ast.IfExp):
        body, orelse = _kinds_of(arg.body), _kinds_of(arg.orelse)
        return None if body is None or orelse is None else body | orelse
    return None


def _names_to_values(target: ast.expr, value: ast.expr) -> list[tuple[str, ast.expr]]:
    """(name, value) for each name an assignment binds: `a = v`, and element-wise `a, b = v, w` (nested too). A tuple target from anything
    else (`a, b = f()`) binds no value the gate can read."""
    if isinstance(target, ast.Name):
        return [(target.id, value)]
    if (
        isinstance(target, ast.Tuple | ast.List)
        and isinstance(value, ast.Tuple | ast.List)
        and len(target.elts) == len(value.elts)
    ):
        return [pair for t, v in zip(target.elts, value.elts, strict=True) for pair in _names_to_values(t, v)]
    return []


def _bound(tree: ast.AST, held: Callable[[ast.expr, set[str]], bool]) -> set[str]:
    """The names the file binds (`name = <value>`) to a value `held` accepts, given the names found so far: an alias of an alias included."""
    pairs = [
        pair
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign | ast.AnnAssign) and n.value is not None
        for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
        for pair in _names_to_values(t, n.value)
    ]
    names: set[str] = set()
    while new := {name for name, value in pairs if name not in names and held(value, names)}:
        names |= new
    return names


def _is_event_log_call(node: ast.expr) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id == "EventLog") or (isinstance(f, ast.Attribute) and f.attr == "EventLog")


def _raw_on(call: ast.Call) -> bool:
    """An `EventLog(...)` whose `raw` argument is given and not a False-like constant: the constructor opens the raw log's first segment."""
    raw = next(
        (k.value for k in call.keywords if k.arg == "raw"), call.args[RAW_ARG] if len(call.args) > RAW_ARG else None
    )
    return raw is not None and not (isinstance(raw, ast.Constant) and not raw.value)


def _is_log(node: ast.expr, logs: set[str]) -> bool:
    """`<x>.log`, a name `log`, or a name in `logs` (bound to an EventLog)."""
    if isinstance(node, ast.Attribute):
        return node.attr == "log"
    return isinstance(node, ast.Name) and (node.id == "log" or node.id in logs)


def _is_raw(node: ast.expr, logs: set[str], raws: set[str]) -> bool:
    """`<log>.raw`, or a name in `raws` (bound to one)."""
    if isinstance(node, ast.Attribute):
        return node.attr == "raw" and _is_log(node.value, logs)
    return isinstance(node, ast.Name) and node.id in raws


def _call_kinds(node: ast.Call, logs: set[str], raws: set[str]) -> set[str] | None:
    """The kinds one call writes (empty: not a log write), or None for an `add` whose kind the gate cannot read."""
    if _is_event_log_call(node):
        return {"clock"} if _raw_on(node) else set()
    f = node.func
    if not isinstance(f, ast.Attribute):
        return set()
    if _is_raw(f.value, logs, raws) and f.attr in VIA_WRITER:
        return set(VIA_WRITER[f.attr])
    if _is_log(f.value, logs) and f.attr in VIA_METHOD:
        return set(VIA_METHOD[f.attr])
    if _is_log(f.value, logs) and f.attr == "add":
        return _kinds_of(node.args[0]) if node.args else None
    return set()


def written_kinds(text: str) -> tuple[set[str], list[int]]:
    """The log kinds a Python file writes (each EventLog `add`; each other EventLog and raw-log writer it calls, VIA_METHOD and VIA_WRITER; the
    `clock` line of an `EventLog(..., raw=...)` it builds), and the lines of each `add` whose kind the gate cannot read."""
    tree = ast.parse(text)
    logs = _bound(tree, lambda v, names: _is_log(v, names) or _is_event_log_call(v))
    raws = _bound(tree, lambda v, names: _is_raw(v, logs, names))
    kinds: set[str] = set()
    unread: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            got = _call_kinds(node, logs, raws)
            if got is None:
                unread.append(node.lineno)
            else:
                kinds |= got
    return kinds, sorted(unread)


def _coverage(cwd: Path, spec: dict[str, Any]) -> list[str]:
    """Every log kind an old Python file writes (`written_kinds`) has an item on that file: an unlisted kind is invisible to the gate otherwise."""
    out: list[str] = []
    for path in _paths_of(spec):
        f = cwd / path
        if not (path.endswith(".py") and f.is_file()):
            continue
        try:
            kinds, unread = written_kinds(f.read_text(errors="replace"))
        except SyntaxError as e:
            out.append(
                f"{path} does not parse ({e.msg}, line {e.lineno}): the gate cannot read the log kinds it writes"
            )
            continue
        out += [
            f"{path}:{line} adds a log kind the gate cannot read (not a string, or a conditional of strings): name it at the call"
            for line in unread
        ]
        for kind in sorted(kinds):
            if not _covers(spec, path, kind):
                out.append(
                    f"{path} writes log kind {kind!r} with no item log:{kind} (or log:{kind}.{Path(path).stem}) on that file"
                )
    return out


def importers(cwd: Path) -> dict[str, set[str]]:
    """Each repo file -> the repo files outside tests/ that import it directly (source/closure.py's reading of an import): a test is not a
    user that keeps a module alive."""
    files = git(cwd, "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.py").split()
    out: dict[str, set[str]] = {}
    for f in files:
        if f.startswith("tests/") or not (cwd / f).is_file():
            continue
        try:
            found = closure.direct(cwd, f)
        except SyntaxError:
            continue  # (an unparsable file names no import; the coverage check reports an old one)
        for m in found:
            out.setdefault(m, set()).add(f)
    return out


def _new_sides(spec: dict[str, Any]) -> set[str]:
    return {i["new"]["file"] for i in spec["items"] if i.get("new")}


def _unused_new_sides(cwd: Path, spec: dict[str, Any], users: dict[str, set[str]], olds: set[str]) -> list[str]:
    """A mapped item's Python new side is used by something that stays: an importer that is neither an old path nor a test. Otherwise the
    mapping is proved by a test that calls it directly while the running code never reaches it (#1454: espota.py, imported only by
    realmachine.py, held log:esp_flash mapped). A Rust new side is reached through the daemon, out of this check."""
    out: list[str] = []
    for item in spec["items"]:
        f = item["new"]["file"] if item["status"] == "mapped" and item.get("new") else None
        if f and f.endswith(".py") and (cwd / f).is_file() and not users.get(f, set()) - olds:
            by = ", ".join(sorted(users.get(f, set()))) or "nothing"
            out.append(f"mapped item {item['key']}: its new side {f} is used only by old paths (imported by {by})")
    return out


def _retiring(cwd: Path, spec: dict[str, Any], users: dict[str, set[str]], olds: set[str]) -> list[str]:
    """A module this migration's old paths import that nothing but old paths imports (tests aside) retires with them: it is an old path too, or
    what it writes and does leaves the migration's view (#1439 review: host/link/faulttext.py wrote `state` and `fault_text` for linkcore.py)."""
    mine = {p for p in spec["old_paths"] if (cwd / p).is_file()}
    new_side = _new_sides(spec)  # an item's new side, mapped or planned: not retiring (new_paths alone exempts nothing)
    out: list[str] = []
    for m in sorted({m for m, by in users.items() if by & mine} - olds - new_side):
        if Path(m).name != "__init__.py" and users[m] <= olds:
            out.append(
                f"{m} is imported only by old paths ({', '.join(sorted(users[m]))}): it retires with them, so list it in old_paths"
            )
    return out


def _state_problems(
    cwd: Path, spec: dict[str, Any], users: dict[str, set[str]] | None = None, olds: frozenset[str] = frozenset()
) -> list[str]:
    state = spec["state"]
    terminal = state in TERMINAL
    gone = {path for path in spec["old_paths"] if not (cwd / path).is_file()}
    out = _path_problems(cwd, spec, state) + _tagged("switch", _side(cwd, spec["switch"], not terminal))
    for item in spec["items"]:
        out += _item_problems(cwd, item, state, gone, frozenset(spec["new_paths"]))
    if not terminal:
        out += _coverage(cwd, spec)
        if users is not None:
            out += _retiring(cwd, spec, users, set(olds)) + _unused_new_sides(cwd, spec, users, set(olds))
    keys = [i["key"] for i in spec["items"]]
    return out + [f"duplicate key {k}" for k in sorted({k for k in keys if keys.count(k) > 1})]


def structure(cwd: Path) -> list[str]:
    """Every migration file in the working tree: its shape, then its state."""
    out: list[str] = []
    found = specs(cwd, None)
    open_ = [
        s
        for s in found.values()
        if isinstance(s, dict) and s.get("state") == "open" and isinstance(s.get("old_paths"), list)
    ]
    olds = frozenset(p for s in open_ for p in s["old_paths"] if isinstance(p, str) and (cwd / p).is_file())
    users = importers(cwd) if open_ else None
    for rel, spec in found.items():
        problems = ["not a JSON object"] if spec is None else _shape(spec) or _state_problems(cwd, spec, users, olds)
        out += [f"{rel}: {p}" for p in problems]
    return out


# -- history: what each commit may do --------------------------------------------------------------------------------------------------------


def _lines(diff: str) -> tuple[Counter[str], Counter[str]]:
    """The added and the removed non-blank lines of a zero-context diff, its hunks only."""
    adds: Counter[str] = Counter()
    dels: Counter[str] = Counter()
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git"):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line[:1] in ("+", "-") and line[1:].strip():
            (adds if line[0] == "+" else dels)[line[1:]] += 1
    return adds, dels


def _name_status(cwd: Path, p: str, c: str) -> list[list[str]]:
    return [row.split("\t") for row in git(cwd, "diff", "--name-status", "-M", p, c).splitlines() if row]


def _added(cwd: Path, p: str, c: str, paths: list[str]) -> int:
    """Lines the commit adds to these paths that no line it removes from them accounts for."""
    adds, dels = _lines(git(cwd, "diff", "-U0", "-M", p, c, "--", *paths))
    return sum((adds - dels).values())


def _freeze(cwd: Path, p: str, c: str, sha: str, body: str, protected: dict[str, str]) -> list[str]:
    why = OLD_PATH.findall(body)
    out: list[str] = []
    for row in _name_status(cwd, p, c):
        if row[0].startswith("D"):
            continue
        hit = [path for path in row[1:] if path in protected]
        if not hit or not (added := _added(cwd, p, c, row[1:])):
            continue
        for path in hit:
            if why:
                out += [f"audit: {sha} Old-path {path} +{added}: {reason}" for reason in why]
            else:
                out.append(
                    f"{sha} adds {added} line(s) to {path}, an old path of {protected[path]}: move the fix into the new implementation, "
                    "or add an `Old-path: <why>` trailer"
                )
    return out


def _audited(
    sha: str,
    rel: str,
    gone: list[str],
    body: str,
    refusal: str,
    trailer: re.Pattern[str] = PARITY_DROP,
    name: str = "Parity-drop",
) -> list[str]:
    """What a commit drops from a migration: refused, unless its trailer audits each drop."""
    why = trailer.findall(body)
    if not why:
        return [f"{rel}: {refusal} in {sha} without its {name}: <why> trailer: {gone}"]
    return [f"audit: {sha} {name} {rel} {key}: {reason}" for key in gone for reason in why]


def _tree(cwd: Path, rev: str) -> set[str]:
    return set(git(cwd, "ls-tree", "-r", "--name-only", rev).splitlines())


def _text_at(cwd: Path, rev: str, side: dict[str, Any]) -> bool:
    """The side's text is in its file at rev; a file that is not there at rev does not hold it."""
    proc = subprocess.run(
        ["git", "show", f"{rev}:{side['file']}"], cwd=cwd, capture_output=True, text=True, errors="replace"
    )
    return proc.returncode == 0 and side["text"] in proc.stdout


def _joins(
    cwd: Path,
    c: str,
    sha: str,
    before: dict[str, dict[str, Any] | None],
    after: dict[str, dict[str, Any] | None],
) -> list[str]:
    """A path may join old_paths at any time, if git has had it: one that never existed (git log finds no commit) is a typo."""
    out: list[str] = []
    for rel, spec in after.items():
        for path in sorted(set(_paths_of(spec)) - set(_paths_of(before.get(rel)))):
            if not git(cwd, "log", "-1", "--format=%H", c, "--", path).strip():
                out.append(
                    f"{rel}: {path} joins old_paths in {sha}, which git has never had: a typo, or a path that never existed"
                )
    return out


def _path_drops(sha: str, rel: str, old: dict[str, Any], new: dict[str, Any], body: str) -> list[str]:
    """An old path leaves old_paths only with an Old-path-drop trailer: the list is the record of what the migration replaced."""
    gone = sorted(set(_paths_of(old)) - set(_paths_of(new)))
    return _audited(sha, rel, gone, body, "old_paths removed", OLD_PATH_DROP, "Old-path-drop") if gone else []


def _open_drops(sha: str, rel: str, old: dict[str, Any], new: dict[str, Any], body: str) -> list[str]:
    """An open migration keeps its items: an item leaves only with a Parity-drop trailer."""
    gone = sorted(_keys_of(old) - _keys_of(new))
    out = _audited(sha, rel, gone, body, "items removed") if gone else []
    return out + _path_drops(sha, rel, old, new, body)


def _terminal_drops(sha: str, rel: str, old: dict[str, Any], new: dict[str, Any], body: str) -> list[str]:
    """A terminal migration's guard is its items and its switch (each drop needs a Parity-drop trailer) and its old_paths (Old-path-drop)."""
    dropped = [f"item {k}" for k in sorted(_keys_of(old) - _keys_of(new))]
    if old.get("switch") != new.get("switch"):
        dropped.append("switch")
    out = _audited(sha, rel, dropped, body, "guard removed") if dropped else []
    return out + _path_drops(sha, rel, old, new, body)


def _edits(
    sha: str,
    body: str,
    before: dict[str, dict[str, Any] | None],
    after: dict[str, dict[str, Any] | None],
) -> list[str]:
    """What a commit does to a migration it keeps: removes items, old paths, the switch or the file, each with its trailer."""
    out: list[str] = []
    for rel, old in before.items():
        if old is None or not (_is_open(old) or _terminal(old)):
            continue
        if rel not in after:
            if _terminal(old):
                out += _audited(sha, rel, ["the file"], body, "migration deleted")
            else:
                out.append(f"{rel}: open migration deleted in {sha}")
            continue
        new = after[rel]
        if new is None:
            out.append(f"{rel}: not a JSON object at {sha}")
        elif _terminal(old):
            out += _terminal_drops(sha, rel, old, new, body)
        else:
            out += _open_drops(sha, rel, old, new, body)
    return out


def _open_on(spec: dict[str, Any] | None, files: set[str]) -> dict[str, str]:
    """{key: old file} of a migration's open items whose old file is one of `files`."""
    items = (spec or {}).get("items")
    found = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    return {
        i["key"]: i["old"]["file"]
        for i in found
        if i.get("status") == "open" and isinstance(i.get("old"), dict) and i["old"].get("file") in files
    }


def _mapped_keys(spec: dict[str, Any]) -> set[str]:
    items = spec.get("items")
    return (
        {i["key"] for i in items if isinstance(i, dict) and i.get("status") == "mapped"}
        if isinstance(items, list)
        else set()
    )


def _orphans(before: dict[str, Any] | None, after: dict[str, Any], deleted: set[str]) -> list[str]:
    """`key (file)` of each item open on a deleted file: open on it after the commit, or open on it before and still open after wherever its
    old side now points (fw-safety on #1314: a copy of the text moved outside old_paths in the same commit). A key the commit removes is
    _edits' to audit; one it maps is carried by its new side."""
    still = _keys_of(after) - _mapped_keys(after)
    on = {k: f for k, f in _open_on(before, deleted).items() if k in still} | _open_on(after, deleted)
    return [f"{k} ({f})" for k, f in sorted(on.items())]


def _orphaned(
    cwd: Path,
    p: str,
    c: str,
    sha: str,
    before: dict[str, dict[str, Any] | None],
    after: dict[str, dict[str, Any] | None],
    body: str,
) -> list[str]:
    """An old file deleted (or renamed away) while its migration stays open and an item on it is still open: that file was the only place the
    item's measurement, log or test lived, so its parity goes with it, audited as an item removal is (#1314). Mapping the item in the same
    commit (its new side carries it) or retiring the migration (each open item then cites its issue) needs no trailer."""
    still_open = {rel: spec for rel, spec in after.items() if spec is not None and _is_open(spec)}
    if not still_open:
        return []
    before_tree, after_tree = _tree(cwd, p), _tree(cwd, c)
    out: list[str] = []
    for rel in sorted(still_open):
        # (a path dropped from the list in the same commit counts too)
        listed = set(_paths_of(before.get(rel))) | set(_paths_of(still_open[rel]))
        deleted = {path for path in listed if path in before_tree and path not in after_tree}
        gone = _orphans(before.get(rel), still_open[rel], deleted)
        if gone:
            out += _audited(sha, rel, gone, body, "old path deleted under its open items")
    return out


def _protected(before: dict[str, dict[str, Any] | None], after: dict[str, dict[str, Any] | None]) -> dict[str, str]:
    """The old paths of every migration open before or after the commit, each with its migration."""
    out: dict[str, str] = {}
    for side in (before, after):
        for rel, spec in side.items():
            if _is_open(spec):
                out.update({path: rel for path in _paths_of(spec)})
    return out


def _guards(
    before: dict[str, dict[str, Any] | None], after: dict[str, dict[str, Any] | None]
) -> list[tuple[str, dict[str, Any]]]:
    """The terminal migrations on either side of a commit: the old side they retired stays out across it."""
    return [
        (rel, spec) for side in (before, after) for rel, spec in side.items() if spec is not None and _terminal(spec)
    ]


def _returned_paths(
    cwd: Path,
    p: str,
    c: str,
    sha: str,
    before: dict[str, dict[str, Any] | None],
    after: dict[str, dict[str, Any] | None],
) -> list[str]:
    """A listed old path the parent lacked never comes back, in an open or a terminal migration, and no trailer excuses it."""
    listed = {
        rel: sorted(set(_paths_of(before.get(rel))) | set(_paths_of(after.get(rel))))
        for rel in set(before) | set(after)
    }
    if not any(listed.values()):
        return []
    before_tree, after_tree = _tree(cwd, p), _tree(cwd, c)
    return [
        f"{sha} re-adds {path}, an old path of {rel}: an absent old path does not come back"
        for rel in sorted(listed)
        for path in listed[rel]
        if path not in before_tree and path in after_tree
    ]


def _switch_returns(cwd: Path, p: str, c: str, sha: str, guards: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """A terminal migration's switch text never comes back either."""
    out: list[str] = []
    for rel, spec in guards:
        switch = spec.get("switch")
        if switch is not None and _side_ok(switch) and _text_at(cwd, c, switch) and not _text_at(cwd, p, switch):
            state = spec.get("state")
            out.append(
                f"{sha} re-adds the switch text {switch['text']!r} to {switch['file']}, the switch of {rel} ({state})"
            )
    return out


def _reintroduced(
    cwd: Path,
    p: str,
    c: str,
    sha: str,
    before: dict[str, dict[str, Any] | None],
    after: dict[str, dict[str, Any] | None],
) -> list[str]:
    """Nothing a migration listed and the parent lacked comes back, and a terminal migration's switch text never does."""
    out = _returned_paths(cwd, p, c, sha, before, after) + _switch_returns(cwd, p, c, sha, _guards(before, after))
    return list(dict.fromkeys(out))


def _commit_problems(cwd: Path, c: str) -> list[str]:
    sha = c[:9]
    p = git(cwd, "rev-parse", f"{c}^").strip()
    before, after = specs(cwd, p), specs(cwd, c)
    body = git(cwd, "log", "-1", "--format=%B", c)
    protected = _protected(before, after)
    out = _freeze(cwd, p, c, sha, body, protected) if protected else []
    return (
        out
        + _joins(cwd, c, sha, before, after)
        + _reintroduced(cwd, p, c, sha, before, after)
        + _edits(sha, body, before, after)
        + _orphaned(cwd, p, c, sha, before, after, body)
    )


def history(cwd: Path, base: str, head: str) -> list[str]:
    out: list[str] = []
    for c in git(cwd, "rev-list", "--reverse", "--no-merges", f"{base}..{head}").split():
        out += _commit_problems(cwd, c)
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: migration_gate.py <base> <head>", file=sys.stderr)
        return 2
    try:
        msgs = structure(ROOT) + history(ROOT, argv[0], argv[1])
    except subprocess.CalledProcessError as err:
        print(f"migration_gate: git failed: {err.stderr}", file=sys.stderr)
        return 2
    for m in msgs:
        print(m, file=sys.stdout if m.startswith("audit: ") else sys.stderr)
    return 1 if any(not m.startswith("audit: ") for m in msgs) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
