"""X25 instrumentation (tools/felix-state.sh, tools/felix-run.sh): the state dump names an orphaned queue entry (a dead submitter) and a live one;
felix-run's uv sync is logged and bounded, and its heartbeat is wired. Pure: the lane directory is a temp dir, nothing runs on felix."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid  # its pid is gone: a submitter that died


def test_the_state_dump_names_a_dead_submitter_and_a_live_one(tmp_path):
    q = tmp_path / "queue"
    q.mkdir()
    dead = _dead_pid()
    (q / f"10000000001-{dead}-1").write_text("")  # an orphan: its submitter is gone
    (q / f"10000000002-{os.getpid()}-1").write_text("")  # a waiter whose submitter is this test (alive)
    out = subprocess.run(["sh", str(ROOT / "tools" / "felix-state.sh")], capture_output=True, text=True,
                         env={**os.environ, "SP2_LANE_DIR": str(tmp_path)}, timeout=60)
    assert out.returncode == 0, out.stderr
    assert f"submitter {dead} DEAD" in out.stdout
    assert f"submitter {os.getpid()} alive" in out.stdout
    assert "admit.lock holders: 0" in out.stdout and "uv cache lock holders:" in out.stdout


def test_the_state_dump_is_empty_for_an_empty_lane(tmp_path):
    out = subprocess.run(["sh", str(ROOT / "tools" / "felix-state.sh")], capture_output=True, text=True,
                         env={**os.environ, "SP2_LANE_DIR": str(tmp_path)}, timeout=60)
    assert out.returncode == 0 and "queue " not in out.stdout


def test_felix_run_uses_the_keyed_venv_and_wires_the_heartbeat():
    src = (ROOT / "tools" / "felix-run.sh").read_text()
    assert subprocess.run(["sh", "-n", str(ROOT / "tools" / "felix-run.sh")], capture_output=True).returncode == 0
    assert "sh tools/felix-venv.sh ensure" in src  # the venv for this uv.lock: built once, stamped, then used as it is
    assert "UV_PROJECT_ENVIRONMENT=$(q \"$venv\")" in src and "UV_NO_SYNC=1" in src  # the job runs in it, with no sync of its own
    assert "uv sync --frozen --group rl -q" not in src  # the per-run silent sync is gone (X25)
    assert "tools/felix-state.sh" in src and "heartbeat_start" in src and "heartbeat_stop" in src
    assert "SP2_FELIX_HEARTBEAT_S" in src


def test_the_heartbeat_stops_its_sleep_so_no_orphan_holds_the_callers_pipe():
    """X25 follow-up: felix-run's heartbeat slept in the foreground of a background loop; an early exit left the sleep holding the caller's
    stdout for up to SP2_FELIX_HEARTBEAT_S (test_lane_place timed out at 60 s). The stop now kills the sleep first."""
    src = (ROOT / "tools" / "felix-run.sh").read_text()
    assert "sleep \"$_hb_every\" & wait $!" in src and "pkill -P \"$hb_pid\"" in src
