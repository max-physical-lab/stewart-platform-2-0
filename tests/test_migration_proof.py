"""tools/migration_proof.py (CLAUDE.md rule 11, the proof half): which migrations a diff makes the proof run for, and which tests they name.

The runs themselves are jobdesk work (`jobdesk parity-proof`); these cases read the selection and the Rust path rule without running a test.
"""

from pathlib import Path
from typing import Any

import pytest

from tools.migration_proof import mapped_tests, run, selected


def _migration(state: str = "open", test: str | None = "tests/test_new.py::test_a") -> dict[str, Any]:
    return {
        "schema": "parity/2",
        "owner": "test",
        "opened": "2026-12-17",
        "state": state,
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
                "test": test,
            }
        ],
    }


def test_only_mapped_items_name_tests_to_prove() -> None:
    spec = _migration()
    spec["items"].append(
        {
            "key": "log:x",
            "kind": "log",
            "status": "open",
            "proved_on": "old",
            "old": {"file": "a", "text": "b"},
            "new": None,
            "test": None,
        }
    )
    assert mapped_tests(spec) == ["tests/test_new.py::test_a"]


def test_a_migration_the_diff_does_not_touch_is_not_proved() -> None:
    assert selected({"m": _migration()}, {"m": _migration()}, {"unrelated.py"}, full=False) == []


def test_a_diff_touching_a_path_of_the_migration_proves_it() -> None:
    assert selected({"m": _migration()}, {"m": _migration()}, {"host/new.py"}, full=False) == ["m"]


def test_a_diff_touching_a_mapped_tests_file_proves_it() -> None:
    assert selected({"m": _migration()}, {"m": _migration()}, {"tests/test_new.py"}, full=False) == ["m"]


def test_a_transition_to_done_proves_it_without_a_touch() -> None:
    assert selected({"m": _migration("open")}, {"m": _migration("done")}, set(), full=False) == ["m"]


def test_a_transition_to_retired_proves_it_without_a_touch() -> None:
    assert selected({"m": _migration("open")}, {"m": _migration("retired")}, set(), full=False) == ["m"]


def test_a_retired_migration_that_stays_retired_is_not_proved_without_a_touch() -> None:
    assert selected({"m": _migration("retired")}, {"m": _migration("retired")}, set(), full=False) == []


def test_full_proves_every_migration() -> None:
    assert selected({}, {"m": _migration(), "n": _migration()}, set(), full=True) == ["m", "n"]


def test_a_rust_proof_outside_rtcore_is_refused_without_running_cargo() -> None:
    problems = run(["host/accel.rs::check_jump"])
    assert len(problems) == 1
    assert "rtcore/crates" in problems[0]


def test_running_nothing_returns_no_failures() -> None:
    assert run([]) == []


def test_a_node_without_cargo_refuses_the_rust_proof(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # an empty PATH and HOME: no cargo on PATH, and none in the rustup directory
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    problems = run(["rtcore/crates/sp2-core/src/lib.rs::check_jump"])
    assert len(problems) == 1
    assert "no cargo on this node" in problems[0]
