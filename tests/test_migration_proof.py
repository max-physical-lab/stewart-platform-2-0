"""tools/migration_proof.py (CLAUDE.md rule 11, the proof half): which migrations a diff makes the proof run for, and which tests they name.

The runs themselves are jobdesk work (`jobdesk parity-proof`); these cases read the selection and the Rust path rule without running a test.
"""

import contextlib
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tools.migration_proof import mapped_tests, run, selected, unspawned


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


def test_a_proof_run_past_its_limit_ends_with_its_whole_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#1394: a proof run that stops making progress must end, or it holds the land queue (job 28887: 2 h 20 min at 0 % CPU). The stand-in
    is #1393's shape: the run itself exits at once, but a child it left behind keeps the output pipe open, so waiting for the output never
    ends. Past the limit the whole group goes, that child included."""
    from tools import migration_proof

    monkeypatch.setattr(migration_proof, "LIMIT_S", 1.0)
    t0 = time.monotonic()
    rc, output = migration_proof.bounded(["sh", "-c", "sleep 60 & echo left $!"], tmp_path, dict(os.environ))
    took = time.monotonic() - t0
    assert rc == -1
    assert "stopped after 1 s" in output and "#1394" in output
    assert took < 10, f"the run took {took:.1f} s: the limit did not end it"
    left = int(output.split("left ")[1].split()[0])
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:  # (the orphan is reaped by launchd/init a moment after the kill)
        try:
            os.kill(left, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"the child the run left behind (pid {left}) outlived the limit")


def test_a_proof_run_whose_output_a_process_outside_its_group_holds_still_ends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#1394 review: a child in a session of its own survives the group kill and holds the output pipe. The drain after the kill is
    bounded too, and what was read before it is kept."""
    from tools import migration_proof

    monkeypatch.setattr(migration_proof, "LIMIT_S", 1.0)
    monkeypatch.setattr(migration_proof, "DRAIN_S", 1.0)
    escape = "import subprocess; p = subprocess.Popen(['sleep', '60'], start_new_session=True); print('left', p.pid, flush=True)"
    t0 = time.monotonic()
    rc, output = migration_proof.bounded(
        [sys.executable, "-c", escape + "; import time; time.sleep(60)"], tmp_path, dict(os.environ)
    )
    took = time.monotonic() - t0
    left = int(output.split("left ")[1].split()[0])
    with contextlib.suppress(ProcessLookupError):  # (outside the group on purpose: this test ends it, if it still runs)
        os.kill(left, signal.SIGKILL)
    assert rc == -1
    assert "still held its output" in output
    assert took < 10, f"the run took {took:.1f} s: the drain after the kill waited on the escaped child"


def test_a_proof_run_within_its_limit_reports_its_exit_code_and_output(tmp_path: Path) -> None:
    from tools import migration_proof

    assert migration_proof.bounded(["sh", "-c", "echo out; echo err >&2; exit 3"], tmp_path, dict(os.environ)) == (
        3,
        "out\nerr\n",
    )


# -- #1292: a mapped Python test proves the new side only by spawning the real daemon -------------------------------------------------------

FAKE_DAEMON = """#!/bin/sh
# A stand-in sp2-daemon: makes the socket file RtDaemonProcess waits for, then lives until it is closed.
while [ $# -gt 0 ]; do
  if [ "$1" = --sock ]; then sock=$2; fi
  shift
done
touch "$sock"
exec sleep 30
"""

TESTS = """import os
from pathlib import Path

from host.rtclient.conn import RtDaemonProcess


def test_names_the_daemon_and_spawns_nothing():
    assert RtDaemonProcess is not None


def test_spawns_the_daemon(tmp_path):
    RtDaemonProcess(Path(os.environ["FAKE_DAEMON"]), "/dev/null", tmp_path / "rig.json").close()
"""


@pytest.fixture
def checkout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A checkout whose tests the proof runs: one that only names the daemon's spawner, one that spawns a stand-in daemon."""
    from tools import migration_proof

    daemon = tmp_path / "bin" / "sp2-daemon"
    daemon.parent.mkdir()
    daemon.write_text(FAKE_DAEMON)
    daemon.chmod(0o755)
    monkeypatch.setenv("FAKE_DAEMON", str(daemon))
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_fake.py").write_text(TESTS)
    # (its tests import this repo's host/ as the real ones do)
    (repo / "conftest.py").write_text(
        f"import sys\n\nsys.path.insert(0, {str(Path(__file__).resolve().parent.parent)!r})\n"
    )
    monkeypatch.setattr(migration_proof, "ROOT", repo)
    return repo


def test_a_mapped_python_test_that_passes_without_spawning_the_daemon_fails_the_proof(checkout: Path) -> None:
    """#1292: a test that names RtMachine or RtDaemonProcess passes the static gate (its AST names one), yet may never start sp2-daemon
    (tests/test_espaux.py's AuxRtMachine stands the daemon in at its RPC). Passing is not proof: the run must have spawned it."""
    problems = run(["tests/test_fake.py::test_names_the_daemon_and_spawns_nothing"])
    assert len(problems) == 1, problems
    assert (
        "tests/test_fake.py::test_names_the_daemon_and_spawns_nothing passed without spawning sp2-daemon" in problems[0]
    )


def test_a_mapped_python_test_that_spawns_the_daemon_proves_it(checkout: Path) -> None:
    assert run(["tests/test_fake.py::test_spawns_the_daemon"]) == []


def test_each_instance_of_a_parametrized_mapped_test_must_spawn_and_one_that_never_ran_is_not_proved() -> None:
    spawns = {"t.py::a[x]": 1, "t.py::a[y]": 0, "t.py::b[x]": 2, "t.py::bc": 0}
    assert unspawned(["t.py::a", "t.py::b", "t.py::gone"], spawns) == ["t.py::a", "t.py::gone"]
