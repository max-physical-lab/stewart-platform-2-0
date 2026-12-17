"""Line B of the daily report (tools/dailyparity.py): the open rewrites in docs/parity/*.json, read from a real git checkout so the days open come
from the file's first commit."""

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools import dailyparity as pa

NOW = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
FIRST = "2026-12-10T00:00:00Z"  # seven days before NOW


def _commit(root: Path, when: str) -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True, env=env)


def _repo(root: Path, spec: dict[str, Any], old: dict[str, str] | None = None) -> Path:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "docs" / "parity").mkdir(parents=True)
    (root / "docs" / "parity" / "x.json").write_text(json.dumps(spec))
    for rel, text in (old or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    _commit(root, FIRST)
    return root


def _rows(result: list[dict[str, Any]] | str) -> list[dict[str, Any]]:
    """The rows of a measured report; a not-measured string fails the test here."""
    assert isinstance(result, list), result
    return result


SPEC: dict[str, Any] = {
    "schema": "parity/1",
    "switch": "pending",
    "items": [
        {
            "key": "a",
            "kind": "measurement",
            "old": {"file": "host/old.py", "text": "x"},
            "new": {"file": "host/new.py", "text": "y"},
            "test": "tests/test_new.py::test_a",
        },
        {
            "key": "b",
            "kind": "log",
            "status": "open",
            "old": {"file": "host/old.py", "text": "z"},
            "new": None,
            "test": None,
        },
    ],
}


def test_each_file_reports_days_open_old_lines_and_the_items_not_mapped_on_the_new_side(tmp_path: Path):
    root = _repo(tmp_path, SPEC, old={"host/old.py": "one\ntwo\nthree\n"})
    rows = pa.migrations(root, NOW)
    assert rows == [
        {
            "name": "x",
            "switch": "pending",
            "days_open": 7,
            "old_lines": 3,
            "unmapped": ["b"],
            "items": 2,
        }
    ]
    assert pa.line(rows) == [
        "B Migrations (docs/parity): x pending, open 7 d, old lines left 3, not mapped on the new side 1 of 2 (b)"
    ]


def test_a_switched_rewrite_whose_old_file_is_gone_has_no_old_lines_left(tmp_path: Path):
    spec = {**SPEC, "switch": "switched", "items": [{**SPEC["items"][0]}]}
    root = _repo(tmp_path, spec)
    (row,) = _rows(pa.migrations(root, NOW))
    assert row["old_lines"] == 0
    assert row["unmapped"] == []


def test_a_file_the_format_does_not_describe_is_a_row_with_its_error(tmp_path: Path):
    root = _repo(tmp_path, {"schema": "parity/9", "switch": "pending", "items": []})
    (row,) = _rows(pa.migrations(root, NOW))
    assert row["name"] == "x" and row["error"].startswith("ValueError: unknown schema 'parity/9'")
    assert pa.line([row]) == ["B Migrations (docs/parity): x: not measured: ValueError: unknown schema 'parity/9'"]


def test_no_parity_directory_is_not_measured(tmp_path: Path):
    result = pa.migrations(tmp_path, NOW)
    assert isinstance(result, str) and result.startswith("not measured: no docs/parity/*.json")
    assert pa.line("not measured: no docs/parity/*.json") == [
        "B Migrations (docs/parity): not measured: no docs/parity/*.json"
    ]


def test_a_file_git_does_not_know_has_no_days_open(tmp_path: Path):
    root = _repo(tmp_path, SPEC)
    (root / "docs" / "parity" / "new.json").write_text(json.dumps(SPEC))  # not committed
    rows = {r["name"]: r for r in _rows(pa.migrations(root, NOW))}
    assert rows["new"]["days_open"] is None
    assert "days open not measured" in pa.line([rows["new"]])[0]


def _at(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def test_old_paths_open_counts_the_old_paths_the_tree_still_holds_at_each_day_end(tmp_path: Path):
    spec = {"schema": "parity/2", "switch": "pending", "old_paths": ["host/a.py", "host/b.py"], "items": []}
    root = _repo(tmp_path, spec, old={"host/a.py": "a\n", "host/b.py": "b\n"})  # its first commit is FIRST (12-10)
    (root / "host" / "a.py").unlink()
    _commit(root, "2026-12-12T00:00:00Z")
    (root / "host" / "b.py").unlink()
    _commit(root, "2026-12-14T00:00:00Z")
    before_first = pa.old_paths_open(root, _at("2026-12-09T23:00:00Z"))
    assert isinstance(before_first, str) and before_first.startswith("not measured: no commit")
    assert pa.old_paths_open(root, _at("2026-12-10T12:00:00Z")) == 2
    assert pa.old_paths_open(root, _at("2026-12-12T12:00:00Z")) == 1
    assert pa.old_paths_open(root, _at("2026-12-14T12:00:00Z")) == 0


def test_old_paths_open_is_not_measured_when_a_parity_file_does_not_read(tmp_path: Path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "docs" / "parity").mkdir(parents=True)
    (tmp_path / "docs" / "parity" / "x.json").write_text("{not json")
    _commit(tmp_path, "2026-12-10T00:00:00Z")
    value = pa.old_paths_open(tmp_path, _at("2026-12-11T00:00:00Z"))
    assert isinstance(value, str) and value.startswith("not measured: docs/parity/x.json")
