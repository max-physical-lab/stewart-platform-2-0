"""tools/migration_gate.py (CLAUDE.md rule 11): a migration file's shape and state, the freeze of its old paths per commit, and its removals.

Each case builds a tmp git repo: a base commit with one open migration (the parity folder's one file), then one commit under test. The structure
cases read the working tree; the history cases run the gate over the commit under test.
"""

import json
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from tools.migration_gate import history, structure

OLD_TEXT = "OLD_A = 1\n" + "".join(f"OLD_{chr(65 + i)} = {i}\n" for i in range(1, 8))
BASE_FILES = {
    "host/old.py": OLD_TEXT,  # the old implementation: an open migration's old path
    "host/new.py": "NEW_A = 1\n",  # the new implementation
    "host/sel.py": "USE_NEW = True\n",  # the switch that picks the new side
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


def test_an_open_item_with_a_new_side_fails(repo: Path) -> None:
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
