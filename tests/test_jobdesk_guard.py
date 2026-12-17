"""conftest.py's gate (CLAUDE.md rule 3; #1275): a pytest run outside a jobdesk task is refused with the queue form of the command, and the
escape hatch SP2_NO_JOBDESK is the only way through, written to a log. Run in a child pytest with its own HOME, so the log is the test's own."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = "tests/test_entrypoints.py"


def _run(tmp_path: Path, **extra: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("JOBDESK_TASK", "SP2_NO_JOBDESK")}
    env["HOME"] = str(tmp_path)
    env.update(extra)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "--co", "-q", "-p", "no:cacheprovider", TARGET],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_a_run_outside_jobdesk_is_refused_with_the_queue_form(tmp_path):
    r = _run(tmp_path)
    assert r.returncode != 0
    assert f"jobdesk test {TARGET}" in r.stdout + r.stderr
    assert not (tmp_path / ".local" / "state" / "sp2" / "no-jobdesk.log").exists()


def test_the_escape_hatch_runs_and_writes_who_and_why(tmp_path):
    r = _run(tmp_path, SP2_NO_JOBDESK="unit test of the guard")
    assert r.returncode == 0, r.stdout + r.stderr
    log = (tmp_path / ".local" / "state" / "sp2" / "no-jobdesk.log").read_text()
    assert "unit test of the guard" in log and TARGET in log


def test_inside_a_jobdesk_task_the_run_passes(tmp_path):
    r = _run(tmp_path, JOBDESK_TASK="guardtest")
    assert r.returncode == 0, r.stdout + r.stderr
