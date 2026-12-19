"""tools/migration_gate.py (CLAUDE.md rule 11): a migration file's shape and state, the freeze of its old paths per commit, and its removals.

Each case builds a tmp git repo: a base commit with one open migration (the parity folder's one file), then one commit under test. The structure
cases read the working tree; the history cases run the gate over the commit under test.
"""

import ast
import json
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from tools.migration_gate import RAW_ARG, VIA_METHOD, VIA_WRITER, history, structure, written_kinds

OLD_TEXT = "OLD_A = 1\n" + "".join(f"OLD_{chr(65 + i)} = {i}\n" for i in range(1, 8))
BASE_FILES = {
    "host/old.py": OLD_TEXT,  # the old implementation: an open migration's old path
    "host/new.py": "NEW_A = 1\n",  # the new implementation
    "host/sel.py": "from host import new\nUSE_NEW = True\n",  # the switch that picks the new side: a live user of it
    # The proof: a Python test whose body names the real daemon's spawner.
    "tests/test_new.py": "def test_a():\n    RtDaemonProcess()\n",
}


def _spec(**over: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "schema": "parity/2",
        "owner": "test",
        "opened": "2026-12-17",
        "state": "open",
        "old_paths": ["host/old.py"],
        "new_paths": ["host/new.py"],
        "switch": {"file": "host/sel.py", "text": "USE_NEW = True"},
        "items": [
            {
                "key": "measurement:a",
                "kind": "measurement",
                "status": "mapped",
                "proved_on": "new",
                "old": {"file": "host/old.py", "text": "OLD_A = 1"},
                "new": {"file": "host/new.py", "text": "NEW_A = 1"},
                "test": "tests/test_new.py::test_a",
            }
        ],
    }
    spec.update(over)
    return spec


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def _commit(repo: Path, files: Mapping[str, str | None], msg: str) -> str:
    for path, text in files.items():
        f = repo / path
        if text is None:
            f.unlink()
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD")


def _put(repo: Path, spec: dict[str, Any]) -> None:
    (repo / "docs/parity").mkdir(parents=True, exist_ok=True)
    (repo / "docs/parity/m.json").write_text(json.dumps(spec))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _commit(tmp_path, {**BASE_FILES, "docs/parity/m.json": json.dumps(_spec())}, "base")
    return tmp_path


def _under_test(repo: Path, files: Mapping[str, str | None], msg: str) -> list[str]:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, files, msg)
    return history(repo, base, head)


# -- structure: the shape and state of the files at head -----------------------------------------------------------------------------------


def test_a_good_open_migration_has_no_problems(repo: Path) -> None:
    assert structure(repo) == []


def test_a_rust_proof_counts_by_its_path_under_rtcore(repo: Path) -> None:
    crate = repo / "rtcore/crates/sp2-core/src/accel.rs"
    crate.parent.mkdir(parents=True)
    crate.write_text("#[test]\nfn check_jump() {}\n")
    _put(repo, _spec(items=[{**_spec()["items"][0], "test": "rtcore/crates/sp2-core/src/accel.rs::check_jump"}]))
    assert structure(repo) == []


def test_a_mapped_test_that_reaches_no_daemon_fails(repo: Path) -> None:
    (repo / "tests/test_new.py").write_text("def test_a():\n    assert 1\n")
    assert any("reaches no real daemon" in p for p in structure(repo))


def test_a_mapped_item_must_be_proved_on_new(repo: Path) -> None:
    spec = _spec()
    spec["items"][0]["proved_on"] = "old"
    _put(repo, spec)
    assert any("mapped needs proved_on 'new'" in p for p in structure(repo))


def test_an_open_item_has_its_old_side_and_no_new_side_or_test(repo: Path) -> None:
    spec = _spec()
    spec["items"] = [{**spec["items"][0], "status": "open", "proved_on": "old", "new": None, "test": None}]
    _put(repo, spec)
    assert structure(repo) == []


def test_an_open_item_with_a_proof_fails(repo: Path) -> None:
    spec = _spec()
    spec["items"][0]["status"] = "open"
    _put(repo, spec)
    assert any("open needs proved_on 'old'" in p for p in structure(repo))


def test_a_marker_field_is_refused(repo: Path) -> None:
    _put(repo, _spec(marker="CARGO_BIN_EXE_sp2-daemon"))
    assert any("keys must be exactly" in p for p in structure(repo))


def test_a_listed_old_path_absent_while_open_is_done_and_passes(repo: Path) -> None:
    (repo / "host/old.py").unlink()
    assert structure(repo) == []


def test_done_refuses_the_old_files_the_switch_and_an_open_item(repo: Path) -> None:
    spec = _spec(state="done")
    spec["items"].append(
        {
            "key": "measurement:b",
            "kind": "measurement",
            "status": "open",
            "proved_on": "old",
            "old": {"file": "host/old.py", "text": "OLD_B = 1"},
            "new": None,
            "test": None,
        }
    )
    _put(repo, spec)
    problems = structure(repo)
    assert any("host/old.py still exists" in p for p in problems)
    assert any("switch: host/sel.py still contains 'USE_NEW = True'" in p for p in problems)
    assert any("measurement:b: still open at done" in p for p in problems)


def test_done_passes_once_the_old_code_and_the_switch_are_gone(repo: Path) -> None:
    (repo / "host/old.py").unlink()
    (repo / "host/sel.py").write_text("")
    _put(repo, _spec(state="done", old_paths=["host/old.py"]))
    assert structure(repo) == []


def test_done_requires_a_kept_file_to_lose_the_old_text(repo: Path) -> None:
    (repo / "host/kept.py").write_text("KEPT = 1\nOLD_A = 1\n")
    (repo / "host/old.py").unlink()
    (repo / "host/sel.py").write_text("")
    spec = _spec(state="done", old_paths=["host/old.py"])
    spec["items"][0]["old"] = {"file": "host/kept.py", "text": "OLD_A = 1"}
    _put(repo, spec)
    assert any("host/kept.py still contains 'OLD_A = 1'" in p for p in structure(repo))


def test_an_old_log_kind_with_no_item_fails_and_an_item_satisfies_it(repo: Path) -> None:
    (repo / "host/old.py").write_text(OLD_TEXT + 'self.log.add("camera_fault", x=1)\n')
    assert any("writes log kind 'camera_fault' with no item log:camera_fault" in p for p in structure(repo))
    spec = _spec()
    spec["items"].append(
        {
            "key": "log:camera_fault",
            "kind": "log",
            "status": "open",
            "proved_on": "old",
            "old": {"file": "host/old.py", "text": "OLD_A = 1"},
            "new": None,
            "test": None,
        }
    )
    _put(repo, spec)
    assert structure(repo) == []


def _log_item(key: str, file: str = "host/old.py") -> dict[str, Any]:
    return {
        "key": key,
        "kind": "log",
        "status": "open",
        "proved_on": "old",
        "old": {"file": file, "text": "OLD_A = 1"},
        "new": None,
        "test": None,
    }


def test_a_raw_log_write_owes_its_records_and_the_clock_anchor_each_segment_opens_with(repo: Path) -> None:
    """#1439: an old file that writes the raw log (`log.raw.up(`) writes two kinds no `log.add` names: the records, and the `clock` line each
    raw segment opens with (host/base/eventlog.py EventLog._anchor). A migration that maps the records but not the anchor fails."""
    (repo / "host/old.py").write_text(OLD_TEXT + "self.log.raw.up(data)\n")
    spec = _spec()
    spec["items"].append(_log_item("log:raw.up"))
    _put(repo, spec)
    problems = structure(repo)
    assert any("writes log kind 'clock' with no item log:clock" in p for p in problems), problems
    assert not any("'raw.up'" in p for p in problems), problems
    spec["items"].append(_log_item("log:clock"))
    _put(repo, spec)
    assert structure(repo) == []


def _self_add(node: ast.AST) -> ast.Call | None:
    """A `self.add(...)` call; None for any other node."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add" and node.args:
        owner = node.func.value
        return node if isinstance(owner, ast.Name) and owner.id == "self" else None
    return None


def _kind(call: ast.Call) -> str | None:
    first = call.args[0]
    return first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None


def _eventlog_classes() -> dict[str, ast.ClassDef]:
    tree = ast.parse((Path(__file__).resolve().parent.parent / "host/base/eventlog.py").read_text())
    return {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}


def _methods(cls: ast.ClassDef) -> dict[str, ast.FunctionDef]:
    return {f.name: f for f in cls.body if isinstance(f, ast.FunctionDef)}


def test_every_kind_the_event_log_writes_itself_is_owed_by_a_raw_writer_or_one_of_its_methods() -> None:
    """VIA_WRITER and VIA_METHOD are the gate's only view of the kinds the event log writes behind an old file's back (#1439, #1446). EventLog
    names each kind it adds (no kind through a variable), and each is owed by a raw writer or by the public method that adds it."""
    event_log = _eventlog_classes()["EventLog"]
    kinds = {_kind(c) for node in ast.walk(event_log) if (c := _self_add(node))}
    assert None not in kinds, "EventLog adds a kind through a variable: the gate cannot owe it"
    owed = {kind for table in (VIA_WRITER, VIA_METHOD) for made in table.values() for kind in made}
    assert kinds - owed == set(), "a kind the event log adds itself that no writer the gate knows owes"


def test_the_methods_the_gate_knows_are_the_event_logs_own_writers_with_their_kinds() -> None:
    """VIA_METHOD is exactly EventLog's public methods other than `add` that add a kind, each with the kinds it adds: a method added, renamed or
    changed fails here, so a call to it in an old file is never unseen (#1446: `log.calibration`)."""
    methods = {
        name: tuple(sorted({k for node in ast.walk(f) if (c := _self_add(node)) and (k := _kind(c))}))
        for name, f in _methods(_eventlog_classes()["EventLog"]).items()
        if not name.startswith("_") and name != "add"
    }
    assert {name: tuple(sorted(kinds)) for name, kinds in VIA_METHOD.items()} == {n: k for n, k in methods.items() if k}


def test_raw_arg_is_where_the_event_log_takes_raw() -> None:
    """RAW_ARG is the position of `raw` in EventLog(...) (self not counted): a reordered signature would leave a positional raw unseen."""
    init = _methods(_eventlog_classes()["EventLog"])["__init__"]
    assert [a.arg for a in init.args.args[1:]].index("raw") == RAW_ARG


OLD_HEAD = "import x\n"


@pytest.mark.parametrize(
    ("code", "kinds"),
    [
        ('self.log.add(\n    "g474_boot", up_ms=1)\n', {"g474_boot"}),  # a digit, the kind on its own line
        ('link.log.add("stop" if e is None else "stop_failed", why=w)\n', {"stop", "stop_failed"}),
        ('self.log.add("a" if x else "b" if y else "c")\n', {"a", "b", "c"}),  # nested conditionals
        (
            'clock, log_ = self.link.clock, self.link.log\nlog_.add("hold_end")\n',
            {"hold_end"},
        ),  # an alias by unpacking (linksup.py)
        ('(a, (b, log_)) = (1, (2, self.log))\nlog_.add("deep")\n', {"deep"}),  # nested unpacking
        ('a, log_ = f()\nlog_.add("unseen")\n', set[str]()),  # a value the gate cannot read binds nothing
        ('a = self.log\nb = a\nb.add("held")\n', {"held"}),  # an alias of an alias
        ("raw = self.log.raw\nraw.up(data)\n", {"raw.up", "clock"}),  # the raw log under another name
        ("self.log.calibration(c)\n", {"calibration"}),  # the event log's own writer
        ("log = EventLog(path, clock, raw=True)\n", {"clock"}),  # the constructor opens the first segment
        ("log = EventLog(path, clock, 100, True)\n", {"clock"}),  # raw by position
        ('ev = EventLog(clock=c)\nev.add("up")\n', {"up"}),  # a log without raw, bound under its own name
        ("self.log = EventLog(path, clock, raw=False)\n", set[str]()),
        ('self.waiting.add(seq)\nother.add("x")\n', set[str]()),  # not an event log
    ],
)
def test_the_gate_reads_each_shape_of_log_write_an_old_file_uses(code: str, kinds: set[str]) -> None:
    """#1446: a kind with a digit, one chosen by a conditional, one written through an alias, by an EventLog method or by the constructor of a raw
    log escaped the `log.add("[a-z_]+"` pattern. Each shape is read from the AST."""
    assert written_kinds(OLD_HEAD + code) == (kinds, [])


def test_a_module_only_old_paths_import_retires_with_them(repo: Path) -> None:
    """#1439 review: host/link/faulttext.py wrote `state` and `fault_text` for linkcore.py alone, outside old_paths, so its kinds had no items and
    the gate was green. A module the old paths import that nothing else imports (a test is not a user) must be an old path itself."""
    (repo / "host/helper.py").write_text("HELP = 1\n")
    (repo / "host/old.py").write_text(OLD_TEXT + "from host import helper\n")
    (repo / "tests/test_helper.py").write_text("from host import helper\n")
    _put(repo, _spec())
    assert any(
        p.endswith(
            "host/helper.py is imported only by old paths (host/old.py): it retires with them, so list it in old_paths"
        )
        for p in structure(repo)
    ), structure(repo)
    _put(repo, _spec(old_paths=["host/old.py", "host/helper.py"]))
    assert structure(repo) == []
    _put(repo, _spec())
    (repo / "host/live.py").write_text("import host.helper\n")  # a live user keeps it
    assert structure(repo) == []


def test_a_mapped_items_new_side_that_only_old_paths_import_fails(repo: Path) -> None:
    """max-physical-lab/stewart-platform-2-0#1454: espota.py, imported only by realmachine.py (old), held log:esp_flash mapped through a test that
    calls it directly. A mapped item's Python new side needs a user that stays: an importer that is neither an old path nor a test."""
    (repo / "host/sel.py").write_text("USE_NEW = True\n")
    (repo / "host/old.py").write_text(OLD_TEXT + "from host import new\n")
    (repo / "tests/test_uses_new.py").write_text("from host import new\n")
    _put(repo, _spec())
    assert any(
        p.endswith(
            "mapped item measurement:a: its new side host/new.py is used only by old paths (imported by host/old.py)"
        )
        for p in structure(repo)
    ), structure(repo)
    (repo / "host/live.py").write_text("import host.new\n")  # a live user: the running code reaches it
    assert structure(repo) == []


def test_new_paths_alone_does_not_exempt_a_module_only_old_paths_import(repo: Path) -> None:
    """Listing a module in new_paths says nothing of who uses it: one that only old paths import still retires with them (the exemption that hid
    max-physical-lab/stewart-platform-2-0#1454)."""
    (repo / "host/helper.py").write_text("HELP = 1\n")
    (repo / "host/old.py").write_text(OLD_TEXT + "from host import helper\n")
    _put(repo, _spec(new_paths=["host/new.py", "host/helper.py"]))
    assert any(
        p.endswith(
            "host/helper.py is imported only by old paths (host/old.py): it retires with them, so list it in old_paths"
        )
        for p in structure(repo)
    ), structure(repo)


def test_an_open_items_planned_new_side_is_not_retiring_and_names_its_issue(repo: Path) -> None:
    """An open item may name the new side it is to be mapped to: that module is not retiring though only old paths import it yet, and the item
    carries the issue that wires it in (log:esp_flash, max-physical-lab/stewart-platform-2-0#1454)."""
    (repo / "host/sel.py").write_text("USE_NEW = True\n")
    (repo / "host/old.py").write_text(OLD_TEXT + "from host import new\n")
    planned = {**_spec()["items"][0], "status": "open", "proved_on": "old", "test": None}
    _put(repo, _spec(items=[planned]))
    assert any("names its planned new side needs issue: N" in p for p in structure(repo)), structure(repo)
    _put(repo, _spec(items=[{**planned, "issue": 1454}]))
    assert structure(repo) == []


def test_a_kind_the_gate_cannot_read_fails_coverage(repo: Path) -> None:
    """A kind passed through a variable is not a kind the gate can owe: the call is named, by line (#1446)."""
    (repo / "host/old.py").write_text(OLD_TEXT + "self.log.add(kind, x=1)\n")
    _put(repo, _spec())
    line = OLD_TEXT.count("\n") + 1
    assert any(f"host/old.py:{line} adds a log kind the gate cannot read" in p for p in structure(repo)), structure(
        repo
    )


def _raw_writers(raw_log: ast.ClassDef) -> set[str]:
    """RawLog's public writers: `add`, and each public method that calls `self.add`."""
    return {
        n
        for n, f in _methods(raw_log).items()
        if not n.startswith("_") and (n == "add" or any(_self_add(x) for x in ast.walk(f)))
    }


def _opened_hooks(event_log: ast.ClassDef) -> list[str]:
    """The EventLog methods passed as `opened=` where the event log builds its RawLog."""
    calls = [
        n
        for n in ast.walk(event_log)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "RawLog"
    ]
    return [k.value.attr for c in calls for k in c.keywords if k.arg == "opened" and isinstance(k.value, ast.Attribute)]


def test_the_raw_writers_the_gate_knows_are_the_raw_logs_writers_and_each_segment_writes_the_clock() -> None:
    """VIA_WRITER lists exactly RawLog's public writers, and the event log builds its raw log with `opened=` the method that adds `clock`: a
    writer added, renamed or no longer writing, or the anchor unhooked, fails here (#1439)."""
    classes = _eventlog_classes()
    assert set(VIA_WRITER) == _raw_writers(classes["RawLog"])
    hooks = _opened_hooks(classes["EventLog"])
    assert hooks, "the event log builds its raw log with no `opened=` hook: no segment writes its clock line"
    hook = _methods(classes["EventLog"])[hooks[0]]
    assert "clock" in {_kind(c) for node in ast.walk(hook) if (c := _self_add(node))}


def _open(key: str, text: str, **over: Any) -> dict[str, Any]:
    """An open item on the fixture's old file: its old side still in the tree, no new side or test."""
    item: dict[str, Any] = {
        "key": key,
        "kind": "measurement",
        "status": "open",
        "proved_on": "old",
        "old": {"file": "host/old.py", "text": text},
        "new": None,
        "test": None,
    }
    item.update(over)
    return item


def _retire(repo: Path, state: str) -> None:
    """The base commit of a terminal migration: its old file gone, its switch emptied, its spec in that state."""
    spec = json.dumps(_spec(state=state))
    _commit(repo, {"host/old.py": None, "host/sel.py": "", "docs/parity/m.json": spec}, f"{state} the migration")


def test_a_retired_migration_passes_once_its_old_files_and_switch_are_gone(repo: Path) -> None:
    (repo / "host/old.py").unlink()
    (repo / "host/sel.py").write_text("")
    _put(repo, _spec(state="retired", items=[_spec()["items"][0], _open("measurement:b", "OLD_B = 1", issue=1285)]))
    assert structure(repo) == []


def test_a_retired_open_item_must_cite_a_positive_issue(repo: Path) -> None:
    (repo / "host/old.py").unlink()
    (repo / "host/sel.py").write_text("")
    spec = _spec(state="retired", items=[_spec()["items"][0], _open("measurement:b", "OLD_B = 1")])
    _put(repo, spec)
    assert any("measurement:b: still open at retired needs an issue" in p for p in structure(repo))
    spec["items"][1]["issue"] = 0
    _put(repo, spec)
    assert any("issue must be a positive GitHub issue number" in p for p in structure(repo))
    spec["items"][1]["issue"] = 1285
    _put(repo, spec)
    assert structure(repo) == []


def test_an_issue_is_kept_on_an_open_item_only(repo: Path) -> None:
    spec = _spec()
    spec["items"][0]["issue"] = 1285
    _put(repo, spec)
    assert any("issue is kept on an open item only" in p for p in structure(repo))


def test_a_retired_migration_refuses_its_old_file_and_its_switch_text(repo: Path) -> None:
    _put(repo, _spec(state="retired"))
    problems = structure(repo)
    assert any("host/old.py still exists (a retired migration's old_paths are gone)" in p for p in problems)
    assert any("switch: host/sel.py still contains 'USE_NEW = True'" in p for p in problems)


def test_a_retired_migration_needs_no_new_paths(repo: Path) -> None:
    (repo / "host/old.py").unlink()
    (repo / "host/sel.py").write_text("")
    _put(repo, _spec(state="retired", new_paths=["host/planned.py"]))
    assert structure(repo) == []


def test_a_safety_flag_must_be_a_boolean_and_the_item_takes_no_other_key(repo: Path) -> None:
    spec = _spec()
    spec["items"][0]["safety"] = True
    _put(repo, spec)
    assert structure(repo) == []
    spec["items"][0]["safety"] = "yes"
    _put(repo, spec)
    assert any("safety must be true or false" in p for p in structure(repo))
    spec["items"][0]["safety"] = False
    spec["items"][0]["marker"] = True
    _put(repo, spec)
    assert any("unknown ['marker']" in p for p in structure(repo))


def test_a_planned_new_path_may_be_missing_while_open(repo: Path) -> None:
    _put(repo, _spec(new_paths=["host/planned.py"]))
    assert structure(repo) == []


def test_a_done_migration_needs_its_new_paths_present(repo: Path) -> None:
    (repo / "host/old.py").unlink()
    (repo / "host/sel.py").write_text("")
    _put(repo, _spec(state="done", old_paths=["host/old.py"], new_paths=["host/planned.py"]))
    assert any("host/planned.py is listed in new_paths but missing" in p for p in structure(repo))


def test_a_log_kind_written_by_two_old_files_needs_an_item_on_each(repo: Path) -> None:
    (repo / "host/old.py").write_text(OLD_TEXT + 'self.log.add("stop", x=1)\n')
    (repo / "host/other.py").write_text('self.log.add("stop", x=1)\n')
    spec = _spec(old_paths=["host/old.py", "host/other.py"])
    spec["items"].append(
        {
            "key": "log:stop.old",
            "kind": "log",
            "status": "open",
            "proved_on": "old",
            "old": {"file": "host/old.py", "text": "OLD_A = 1"},
            "new": None,
            "test": None,
        }
    )
    _put(repo, spec)
    problems = structure(repo)
    assert any("host/other.py writes log kind 'stop' with no item log:stop" in p for p in problems)
    assert not any("host/old.py writes" in p for p in problems)


# -- history: what each commit may do to the old paths and the items ----------------------------------------------------------------------


def test_a_line_added_to_an_old_path_fails(repo: Path) -> None:
    problems = _under_test(repo, {"host/old.py": OLD_TEXT + "OLD_Z = 9\n"}, "touch the old code")
    assert len(problems) == 1
    assert "adds 1 line(s) to host/old.py" in problems[0]


def test_deleting_lines_from_an_old_path_passes(repo: Path) -> None:
    assert _under_test(repo, {"host/old.py": "OLD_A = 1\n"}, "shrink the old code") == []


def test_a_blank_addition_to_an_old_path_passes(repo: Path) -> None:
    assert _under_test(repo, {"host/old.py": OLD_TEXT + "\n"}, "whitespace") == []


def test_an_old_path_trailer_passes_and_is_printed_as_an_audit_line(repo: Path) -> None:
    problems = _under_test(
        repo,
        {"host/old.py": OLD_TEXT + "OLD_Z = 9\n"},
        "keep the old code alive\n\nOld-path: the daemon has no health yet",
    )
    assert problems
    assert all(p.startswith("audit: ") for p in problems)
    assert "the daemon has no health yet" in problems[0]


def test_a_pure_rename_of_an_old_path_passes(repo: Path) -> None:
    assert _under_test(repo, {"host/old.py": None, "host/moved.py": OLD_TEXT}, "move the old code") == []


def test_a_rename_with_an_edit_counts_as_an_addition(repo: Path) -> None:
    problems = _under_test(
        repo, {"host/old.py": None, "host/moved.py": OLD_TEXT + "OLD_Z = 9\n"}, "move and edit the old code"
    )
    assert len(problems) == 1
    assert "adds 1 line(s) to host/old.py" in problems[0]


def test_an_old_path_may_not_leave_the_list_without_an_old_path_drop_trailer(repo: Path) -> None:
    problems = _under_test(repo, {"docs/parity/m.json": json.dumps(_spec(old_paths=[]))}, "unlist the old code")
    assert len(problems) == 1
    assert "old_paths removed" in problems[0] and "host/old.py" in problems[0] and "Old-path-drop" in problems[0]


def test_an_old_path_drop_trailer_audits_the_removal(repo: Path) -> None:
    problems = _under_test(
        repo,
        {"docs/parity/m.json": json.dumps(_spec(old_paths=[]))},
        "unlist the old code\n\nOld-path-drop: the daemon replaced it",
    )
    assert problems
    assert all(p.startswith("audit: ") for p in problems)
    assert "the daemon replaced it" in problems[0]


def test_an_absent_path_from_history_may_join_old_paths(repo: Path) -> None:
    # a codemod deleted the file while the migration was open: retiring lists it, absent from the tree
    _commit(repo, {"host/gone.py": "GONE = 1\n"}, "add the file")
    _commit(repo, {"host/gone.py": None}, "the codemod deletes the file")
    retired = _spec(state="retired", old_paths=["host/old.py", "host/gone.py"])
    files = {"host/old.py": None, "host/sel.py": "", "docs/parity/m.json": json.dumps(retired)}
    assert _under_test(repo, files, "retire the old code; the removed file is listed") == []


def test_a_listed_old_path_deleted_while_open_passes(repo: Path) -> None:
    assert _under_test(repo, {"host/old.py": None}, "a codemod deletes the old file") == []


def _with_open_item(repo: Path) -> None:
    """The fixture's migration with an open item on its old file too: an old measurement the new side does not carry yet."""
    spec = _spec(items=[_spec()["items"][0], _open("measurement:b", "OLD_B = 1")])
    _commit(repo, {"docs/parity/m.json": json.dumps(spec)}, "list an open item")


def test_deleting_an_old_path_that_an_open_item_names_needs_a_parity_drop_trailer(repo: Path) -> None:
    """#1314: the old file is the only place an open item's measurement lives; deleting it drops that parity, as removing the item does."""
    _with_open_item(repo)
    problems = _under_test(repo, {"host/old.py": None}, "a codemod deletes the old file")
    assert any("old path deleted" in p and "measurement:b" in p and "Parity-drop" in p for p in problems), problems


def test_renaming_away_an_old_path_that_an_open_item_names_needs_a_parity_drop_trailer(repo: Path) -> None:
    _with_open_item(repo)
    problems = _under_test(repo, {"host/old.py": None, "host/moved.py": OLD_TEXT}, "move the old file")
    assert any("old path deleted" in p and "measurement:b" in p for p in problems), problems


def test_deleting_an_old_path_that_an_open_item_names_with_a_parity_drop_trailer_is_audited(repo: Path) -> None:
    _with_open_item(repo)
    problems = _under_test(
        repo, {"host/old.py": None}, "delete the old file\n\nParity-drop: b is measured nowhere now, #1"
    )
    assert problems and all(p.startswith("audit: ") for p in problems), problems
    assert any("measurement:b" in p for p in problems)


def test_deleting_an_old_path_while_repointing_its_open_item_elsewhere_needs_a_parity_drop_trailer(repo: Path) -> None:
    """fw-safety's review of #1314: the commit that deletes the old file also points the open item at a file outside old_paths holding a
    copy of its text. The item is still open and its measurement left with the deleted file: the parent's view of the item decides."""
    _with_open_item(repo)
    elsewhere = _open("measurement:b", "OLD_B = 1", old={"file": "host/copy.py", "text": "OLD_B = 1"})
    spec = _spec(items=[_spec()["items"][0], elsewhere])
    files = {"host/old.py": None, "host/copy.py": "OLD_B = 1\n", "docs/parity/m.json": json.dumps(spec)}
    problems = _under_test(repo, files, "move b's text out of the old file and delete it")
    assert any("old path deleted" in p and "measurement:b" in p and "Parity-drop" in p for p in problems), problems


def test_deleting_an_old_path_passes_when_the_commit_maps_its_open_item(repo: Path) -> None:
    _with_open_item(repo)
    mapped = {**_spec()["items"][0], "key": "measurement:b", "old": {"file": "host/old.py", "text": "OLD_B = 1"}}
    spec = _spec(items=[_spec()["items"][0], mapped])
    assert (
        _under_test(repo, {"host/old.py": None, "docs/parity/m.json": json.dumps(spec)}, "map b, delete the old file")
        == []
    )


def test_retiring_with_an_open_item_on_the_deleted_old_path_needs_no_trailer(repo: Path) -> None:
    """Retiring is its own audit: each open item then cites its fix-forward issue (the structure check)."""
    _with_open_item(repo)
    retired = _spec(state="retired", items=[_spec()["items"][0], _open("measurement:b", "OLD_B = 1", issue=1285)])
    files = {"host/old.py": None, "host/sel.py": "", "docs/parity/m.json": json.dumps(retired)}
    assert _under_test(repo, files, "retire the old code") == []


def test_an_absent_open_path_may_not_come_back(repo: Path) -> None:
    assert _under_test(repo, {"host/old.py": None}, "a codemod deletes the old file") == []
    problems = _under_test(repo, {"host/old.py": OLD_TEXT}, "bring the old file back")
    assert any("re-adds host/old.py" in p for p in problems)


def test_a_present_path_may_join_old_paths_and_is_frozen_from_then(repo: Path) -> None:
    _commit(repo, {"host/live.py": "LIVE = 1\n"}, "add a live file")
    spec = _spec(old_paths=["host/old.py", "host/live.py"])
    assert _under_test(repo, {"docs/parity/m.json": json.dumps(spec)}, "list a live file as old code") == []
    problems = _under_test(repo, {"host/live.py": "LIVE = 1\nLIVE_B = 2\n"}, "touch the frozen live file")
    assert len(problems) == 1
    assert "adds 1 line(s) to host/live.py" in problems[0]


def test_a_path_git_never_had_may_not_join_old_paths(repo: Path) -> None:
    spec = _spec(old_paths=["host/old.py", "host/typo.py"])
    problems = _under_test(repo, {"docs/parity/m.json": json.dumps(spec)}, "list a typo")
    assert len(problems) == 1
    assert "host/typo.py" in problems[0] and "never had" in problems[0]


def test_a_migration_opened_with_a_typo_in_old_paths_fails(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _commit(tmp_path, BASE_FILES, "base without a migration")
    spec = _spec(old_paths=["host/old.py", "host/typo.py"])
    problems = _under_test(tmp_path, {"docs/parity/m.json": json.dumps(spec)}, "open the migration with a typo")
    assert any("host/typo.py" in p and "never had" in p for p in problems)


def test_an_item_removal_needs_a_parity_drop_trailer(repo: Path) -> None:
    problems = _under_test(repo, {"docs/parity/m.json": json.dumps(_spec(items=[]))}, "drop the item")
    assert any("items removed" in p and "Parity-drop" in p for p in problems)


def test_an_item_removal_with_a_parity_drop_trailer_is_audited(repo: Path) -> None:
    problems = _under_test(
        repo,
        {"docs/parity/m.json": json.dumps(_spec(items=[]))},
        "drop the item\n\nParity-drop: measurement no longer exists",
    )
    assert problems
    assert all(p.startswith("audit: ") for p in problems)


def test_an_open_migration_may_not_be_deleted(repo: Path) -> None:
    assert any(
        "open migration deleted" in p for p in _under_test(repo, {"docs/parity/m.json": None}, "delete the migration")
    )


def test_a_commit_that_opens_a_migration_may_not_add_to_its_old_path(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _commit(tmp_path, BASE_FILES, "base without a migration")
    problems = _under_test(
        tmp_path,
        {"docs/parity/m.json": json.dumps(_spec()), "host/old.py": OLD_TEXT + "OLD_Z = 9\n"},
        "open the migration and touch its old code",
    )
    assert any("adds 1 line(s) to host/old.py" in p for p in problems)


def test_retiring_an_open_migration_passes_when_its_files_and_switch_go(repo: Path) -> None:
    retired = _spec(state="retired", items=[_spec()["items"][0], _open("measurement:b", "OLD_B = 1", issue=1285)])
    files = {"host/old.py": None, "host/sel.py": "", "docs/parity/m.json": json.dumps(retired)}
    assert _under_test(repo, files, "retire the old code") == []


@pytest.mark.parametrize("state", ["done", "retired"])
def test_a_terminal_migration_may_not_regain_an_old_path_even_with_a_trailer(repo: Path, state: str) -> None:
    _retire(repo, state)
    problems = _under_test(repo, {"host/old.py": OLD_TEXT}, "bring the old code back\n\nOld-path: a reason")
    assert len(problems) == 1
    assert "re-adds host/old.py" in problems[0]


@pytest.mark.parametrize("state", ["done", "retired"])
def test_a_terminal_migration_may_not_regain_its_switch_text(repo: Path, state: str) -> None:
    _retire(repo, state)
    problems = _under_test(repo, {"host/sel.py": "USE_NEW = True\n"}, "put the switch back")
    assert len(problems) == 1
    assert "re-adds the switch text 'USE_NEW = True' to host/sel.py" in problems[0]


@pytest.mark.parametrize("state", ["done", "retired"])
def test_a_terminal_migration_may_not_be_deleted_without_a_trailer(repo: Path, state: str) -> None:
    _retire(repo, state)
    problems = _under_test(repo, {"docs/parity/m.json": None}, "delete the guard")
    assert len(problems) == 1
    assert "migration deleted in" in problems[0] and "Parity-drop" in problems[0]


def test_a_terminal_migration_deletion_with_a_trailer_is_audited(repo: Path) -> None:
    _retire(repo, "retired")
    problems = _under_test(
        repo, {"docs/parity/m.json": None}, "delete the guard\n\nParity-drop: the runner is gone for good"
    )
    assert problems
    assert all(p.startswith("audit: ") for p in problems)


def test_a_terminal_guard_may_not_be_weakened_without_its_trailers(repo: Path) -> None:
    _retire(repo, "retired")
    weaker = _spec(state="retired", old_paths=[], switch={"file": "host/sel.py", "text": "USE_OLD = False"})
    problems = _under_test(repo, {"docs/parity/m.json": json.dumps(weaker)}, "weaken the guard")
    assert len(problems) == 2
    assert any("old_paths removed" in p and "host/old.py" in p and "Old-path-drop" in p for p in problems)
    assert any("guard removed" in p and "'switch'" in p and "Parity-drop" in p for p in problems)


# -- #1560 ruling: a surviving module's old text may stay under a terminal state, on the item's proof ----------------------------------------
# A retired migration whose one item sits in host/kept.py: a module the daemon path imports and this migration lists as a new path.


def _retired_surviving(repo: Path, *, kept_new_path: bool, status: str = "mapped", issue: int | None = None) -> dict:
    (repo / "host/kept.py").write_text("KEPT = 1\nOLD_A = 1\nNEW_A = 1\n")
    (repo / "host/old.py").unlink()
    (repo / "host/sel.py").unlink()
    (repo / "tests/test_rust_side.py").write_text(
        "def test_a():\n    RtMachine()\n"
    )  # a Python proof that names the Rust path
    item: dict[str, Any] = {
        "key": "measurement:a",
        "kind": "measurement",
        "status": status,
        "proved_on": "new" if status == "mapped" else "old",
        "old": {"file": "host/kept.py", "text": "OLD_A = 1"},
        "new": {"file": "host/kept.py", "text": "NEW_A = 1"} if status == "mapped" else None,
        "test": "tests/test_rust_side.py::test_a" if status == "mapped" else None,
    }
    if issue is not None:
        item["issue"] = issue
    new_paths = ["host/new.py", "host/kept.py"] if kept_new_path else ["host/new.py"]
    spec = _spec(
        state="retired", new_paths=new_paths, switch={"file": "host/sel.py", "text": "USE_NEW = True"}, items=[item]
    )
    _put(repo, spec)
    return spec


def test_a_mapped_item_whose_surviving_old_file_is_a_new_path_passes_with_its_rust_proof(repo: Path) -> None:
    _retired_surviving(repo, kept_new_path=True)
    assert [p for p in structure(repo) if "host/kept.py" in p] == []


def test_the_same_item_whose_old_file_is_not_a_new_path_still_fails_the_old_text_check(repo: Path) -> None:
    _retired_surviving(repo, kept_new_path=False)
    assert any("host/kept.py still contains 'OLD_A = 1'" in p for p in structure(repo))


def test_a_surviving_item_neither_mapped_nor_citing_an_issue_fails(repo: Path) -> None:
    _retired_surviving(repo, kept_new_path=True, status="open")
    assert any("still open at retired needs an issue" in p for p in structure(repo))


def test_a_surviving_open_item_that_cites_its_issue_passes(repo: Path) -> None:
    _retired_surviving(repo, kept_new_path=True, status="open", issue=1561)
    assert [p for p in structure(repo) if "measurement:a" in p] == []
