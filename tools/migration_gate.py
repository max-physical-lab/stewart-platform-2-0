"""CLAUDE.md rule 11: a rewrite is a migration, and each one is docs/parity/<name>.json (schema parity/2).

The file names the old files a migration retires (old_paths), the new files that replace them (new_paths), the switch that picks the old
or the new path, and every measurement, log kind and test of the old code, each mapped to its counterpart (items). The state: open while
the old side runs; done when every item is mapped and proved on the new side; retired when the old side is gone and open items remain,
each citing its fix-forward issue (`issue: N`).

`python -I tools/migration_gate.py <base> <head>` is the lint gate. It runs no tests. At head it checks each file's shape and state. Open:
the switch is still in the code, each old file still in the tree holds its items' old text, and every log kind an old file writes has an
item on that file. A listed old path absent from the tree is done: no error, open or not. Done and retired: the old files and the switch
are gone, and they never come back: a commit that re-adds an old path or the switch text fails, with no trailer to excuse it. Done: every
item is mapped and proved on the new side, and every new path exists. Retired: each open item cites an issue. Either way a mapped test must
exist and reach the real daemon (AST). Per commit: old_paths is a monotone set. A path may join at any time if git has had it (one never in
history is a typo), and a path present when it joins is frozen: an open migration's old paths take no added line (a rename's edits count,
a pure move does not). An absent path does not come back. A path leaves the list only with an `Old-path-drop` trailer. An open migration
keeps its items; a terminal one keeps its guard (its items, old paths and switch) and its file. Three trailers are the audited exceptions,
printed as `audit:` lines: `Old-path: <why>` (the open freeze), `Old-path-drop: <why>` (a path leaves old_paths) and `Parity-drop: <why>`
(an item removal from an open migration, and any drop from a terminal one). Running the mapped tests is tools/migration_proof.py. Format:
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
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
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
# The log kinds an old file writes: `log.add("kind"` (also when the kind starts its own line), and the three kinds realrun.py's _stalled
# picks through a variable, which the call alone does not name.
LOG_KIND = re.compile(r"\blog\.add\(\s*\"([a-z_]+)\"")
VIA_VARIABLE = re.compile(r"\"(thread_stall|process_stall|stall_context)\"")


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


def _item_problems(cwd: Path, item: dict[str, Any], state: str, gone: set[str]) -> list[str]:
    key = item["key"]
    mapped = item["status"] == "mapped"
    out: list[str] = []
    if mapped:
        if item["proved_on"] != "new" or item["new"] is None or item["test"] is None:
            out.append(f"{key}: mapped needs proved_on 'new', a new side and a test")
        else:
            out += _tagged(key, _side(cwd, item["new"], True), mapped_problem(cwd, item["test"]))
    elif item["proved_on"] != "old" or item["new"] is not None or item["test"] is not None:
        out.append(f"{key}: open needs proved_on 'old' and no new side or test")
    if not mapped and state == "done":
        out.append(f"{key}: still open at done")
    if not mapped and state == "retired" and "issue" not in item:
        out.append(f"{key}: still open at retired needs an issue: N (its fix-forward issue)")
    if state not in TERMINAL and item["old"]["file"] in gone:
        return out  # a listed old path absent while open is done: its old text went with it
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


def _coverage(cwd: Path, spec: dict[str, Any]) -> list[str]:
    """Every log kind an old Python file writes has an item on that file: an unlisted kind is invisible to the gate otherwise."""
    out: list[str] = []
    for path in _paths_of(spec):
        f = cwd / path
        if not (path.endswith(".py") and f.is_file()):
            continue
        text = f.read_text(errors="replace")
        for kind in sorted(set(LOG_KIND.findall(text)) | set(VIA_VARIABLE.findall(text))):
            if not _covers(spec, path, kind):
                out.append(
                    f"{path} writes log kind {kind!r} with no item log:{kind} (or log:{kind}.{Path(path).stem}) on that file"
                )
    return out


def _state_problems(cwd: Path, spec: dict[str, Any]) -> list[str]:
    state = spec["state"]
    terminal = state in TERMINAL
    gone = {path for path in spec["old_paths"] if not (cwd / path).is_file()}
    out = _path_problems(cwd, spec, state) + _tagged("switch", _side(cwd, spec["switch"], not terminal))
    for item in spec["items"]:
        out += _item_problems(cwd, item, state, gone)
    if not terminal:
        out += _coverage(cwd, spec)
    keys = [i["key"] for i in spec["items"]]
    return out + [f"duplicate key {k}" for k in sorted({k for k in keys if keys.count(k) > 1})]


def structure(cwd: Path) -> list[str]:
    """Every migration file in the working tree: its shape, then its state."""
    out: list[str] = []
    for rel, spec in specs(cwd, None).items():
        problems = ["not a JSON object"] if spec is None else _shape(spec) or _state_problems(cwd, spec)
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
