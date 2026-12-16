"""Instrumentation (tools/felix-state.sh, tools/felix-run.sh): the state dump shows the queue; felix-run's uv sync is logged and bounded,
and its heartbeat is wired. Pure: the queue is a fake one, nothing runs on felix."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_state_dump_shows_the_queue_of_this_mac(tmp_path):
    """What waits, and why, is jobdesk's to say: the dump carries its board (tests/fake_jobdesk.sh stands for it)."""
    env = {**os.environ, "SP2_JOBDESK": str(ROOT / "tests" / "fake_jobdesk.sh"), "FAKE_JOBDESK": str(tmp_path)}
    out = subprocess.run(
        ["sh", str(ROOT / "tools" / "felix-state.sh")], capture_output=True, text=True, env=env, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert "== fake board" in out.stdout and "uv cache lock holders:" in out.stdout
    assert (tmp_path / "calls").read_text() == "board --local\n"


def test_felix_run_uses_the_keyed_venv_and_wires_the_heartbeat():
    src = (ROOT / "tools" / "felix-run.sh").read_text()
    assert subprocess.run(["sh", "-n", str(ROOT / "tools" / "felix-run.sh")], capture_output=True).returncode == 0
    assert "sh tools/felix-venv.sh ensure" in src  # the venv for this uv.lock: built once, stamped, then used as it is
    assert (
        'UV_PROJECT_ENVIRONMENT=$(q "$venv")' in src and "UV_NO_SYNC=1" in src
    )  # the job runs in it, with no sync of its own
    assert "uv sync --frozen --group rl -q" not in src  # the per-run silent sync is gone
    assert "tools/felix-state.sh" in src and "heartbeat_start" in src and "heartbeat_stop" in src
    assert "SP2_FELIX_HEARTBEAT_S" in src


def test_the_heartbeat_stops_its_sleep_so_no_orphan_holds_the_callers_pipe():
    """felix-run's heartbeat slept in the foreground of a background loop; an early exit left the sleep holding the caller's
    stdout for up to SP2_FELIX_HEARTBEAT_S (test_lane_place timed out at 60 s). The stop now kills the sleep first."""
    src = (ROOT / "tools" / "felix-run.sh").read_text()
    assert 'sleep "$_hb_every" & wait $!' in src and 'pkill -P "$hb_pid"' in src
