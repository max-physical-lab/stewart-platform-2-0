"""tools/lane.sh and tools/lane-mem.sh when the process list cannot be read (ps prints nothing): a registered job's record stays, nothing is
admitted beside it, a stopped job is neither resumed nor dropped on a guess, and no job is paused without a SIGSTOP. The ps the lane's
processes run is a shim that fails while <tmp>/ps_fail exists."""

import os
import shutil
import subprocess
import time
from pathlib import Path

from tests.lane_harness import env as lane_env, reaped, stderr  # noqa: F401 — reaped: autouse, the test's lanes are torn down at its end
from tests.test_lane_mem_watchdog import ROOT, job_pids, log, running, start, stopped, waiter
from tests.waiting import wait_until

LANE_MEM = ROOT / "tools" / "lane-mem.sh"


def ps_shim(tmp: Path) -> tuple[str, Path]:
    """PATH with a ps that exits 1 and prints nothing while the returned flag file exists (the real ps otherwise)."""
    d = tmp / "psshim"
    d.mkdir()
    fail = tmp / "ps_fail"
    shim = d / "ps"
    shim.write_text(f"#!/bin/sh\n[ ! -e {fail} ] || exit 1\nexec {shutil.which('ps')} \"$@\"\n")
    shim.chmod(0o755)
    return f"{d}:{os.environ['PATH']}", fail


def test_a_failed_process_list_drops_no_job_record_and_admits_nothing(tmp_path):
    path, fail = ps_shim(tmp_path)
    e = lane_env(tmp_path, 8, SP2_PLAT_AVAIL_GB="1000", SP2_LANE_GB="0.5", PATH=path)
    a = start(tmp_path, "a", e)
    (pid,) = job_pids(tmp_path)
    fail.touch()
    b = waiter(tmp_path, e, 1)  # a free slot and room: admitted at once, were the lane able to count its jobs
    time.sleep(3)
    assert b.poll() is None and not (tmp_path / "ran1").exists(), "admitted while the process list could not be read"
    assert pid in job_pids(tmp_path), "the running job's record was dropped while ps failed"
    fail.unlink()
    assert b.wait(15) == 0, stderr(b)  # the lane can count again: the waiter runs
    (tmp_path / "go").touch()
    assert a.wait(15) == 0


def test_a_paused_jobs_record_stays_while_ps_fails_and_it_resumes_once_ps_works(tmp_path):
    path, fail = ps_shim(tmp_path)
    avail = tmp_path / "avail"
    avail.write_text("10\n")
    e = lane_env(tmp_path, 8, SP2_PLAT_AVAIL_GB="", SP2_PLAT_AVAIL_FILE=str(avail), SP2_PLAT_SWAPUSED_MB="0", SP2_LANE_GB="0.5",
                 SP2_LANE_FLOOR_GB="2", SP2_LANE_WATCH_TICK="0.2", SP2_LANE_SETTLE_S="3", SP2_LANE_WATCH_IDLE_S="2", PATH=path)
    a = start(tmp_path, "a", e)
    (pid,) = job_pids(tmp_path)
    avail.write_text("1.0\n")  # under the floor: the watchdog stops the job
    wait_until(lambda: stopped(tmp_path, "a"), 90, "the job was never paused")
    fail.touch()
    avail.write_text("10\n")  # room again, but ps cannot say whether the job is still there: it stays stopped, its record stays
    time.sleep(4)
    assert stopped(tmp_path, "a"), "resumed on a process list that could not be read"
    assert (tmp_path / "lane" / "paused" / pid).exists(), "the pause record was dropped while ps failed"
    fail.unlink()
    wait_until(lambda: running(tmp_path, "a"), 90, "not resumed once ps works")
    wait_until(lambda: f"RESUME job={pid}" in log(tmp_path), 90, "the resume was never logged")
    assert not (tmp_path / "lane" / "paused" / pid).exists()
    (tmp_path / "go").touch()
    assert a.wait(15) == 0


def test_without_a_process_list_no_job_is_paused_and_no_pause_record_is_dropped_or_written(tmp_path):
    path, fail = ps_shim(tmp_path)
    fail.touch()
    lane = tmp_path / "lane"
    (lane / "paused").mkdir(parents=True)
    (lane / "paused" / "4242").write_text("1 0 a stop from before\n4242 Mon_Jan__1_00:00:00_2001\n")
    e = lane_env(tmp_path, 8, PATH=path)
    script = (f'dir={lane}; floor=2; avail=1.0; sw=0; grew=0; . {ROOT}/tools/plat.sh; . {ROOT}/tools/lane-lib.sh; . {LANE_MEM}; '
              'job_pause 4242 "under the floor"; echo "pause=$?"; '
              'job_pause 4243 "under the floor"; echo "pause_none=$?"; '
              'job_resume 4242; echo "resume=$?"; cont_recorded 4242; echo "cont=$?"')
    out = subprocess.run(["sh", "-c", script], env=e, capture_output=True, text=True)
    assert out.stdout.split() == ["pause=1", "pause_none=1", "resume=2", "cont=2"], out.stdout + out.stderr
    assert (lane / "paused" / "4242").read_text().startswith("1 0 a stop from before"), "the record was rewritten or dropped"
    assert not (lane / "memguard.log").exists() or "PAUSE" not in (lane / "memguard.log").read_text()
    assert not (lane / "paused" / "4243").exists()
