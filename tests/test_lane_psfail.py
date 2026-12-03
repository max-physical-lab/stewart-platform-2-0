"""tools/lane.sh and tools/lane-mem.sh when the process list cannot be read (ps prints nothing): a registered job's record stays, nothing is
admitted beside it, a stopped job is neither resumed nor dropped on a guess, and no job is paused without a SIGSTOP. The ps the lane's
processes run is a shim that fails while <tmp>/ps_fail exists."""

import os
import shutil
import subprocess
from pathlib import Path

from tests.helpers import stderr
from tests.lane_harness import env as lane_env, reaped  # noqa: F401 — reaped: autouse, the test's lanes are torn down at its end
from tests.test_lane_mem_watchdog import ROOT, job_pids, log, ps_probe, running, snapshots, start, stopped, waiter
from tests.waiting import wait_until

LANE_MEM = ROOT / "tools" / "lane-mem.sh"


def ps_shim(tmp: Path) -> tuple[str, Path]:
    """PATH with a ps that exits 1 and prints nothing while the returned flag file exists (the real ps otherwise; ps_probe counts the reads)."""
    fail = tmp / "ps_fail"
    return ps_probe(tmp, fail), fail


def test_a_failed_process_list_drops_no_job_record_and_admits_nothing(tmp_path):
    path, fail = ps_shim(tmp_path)
    e = lane_env(tmp_path, 8, SP2_PLAT_AVAIL_GB="1000", SP2_LANE_GB="0.5", PATH=path)
    a = start(tmp_path, "a", e)
    (pid,) = job_pids(tmp_path)
    fail.touch()
    reads = snapshots(tmp_path)
    b = waiter(tmp_path, e, 1)  # a free slot and room: admitted at once, were the lane able to count its jobs
    wait_until(lambda: snapshots(tmp_path) >= reads + 3, 15, "the lane did not retry its admission three times while ps failed")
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
    e = lane_env(
        tmp_path,
        8,
        SP2_PLAT_AVAIL_GB="",
        SP2_PLAT_AVAIL_FILE=str(avail),
        SP2_PLAT_SWAPUSED_MB="0",
        SP2_LANE_GB="0.5",
        SP2_LANE_FLOOR_GB="2",
        SP2_LANE_WATCH_TICK="0.2",
        SP2_LANE_SETTLE_S="3",
        SP2_LANE_WATCH_IDLE_S="2",
        PATH=path,
    )
    a = start(tmp_path, "a", e)
    (pid,) = job_pids(tmp_path)
    avail.write_text("1.0\n")  # under the floor: the watchdog stops the job
    wait_until(lambda: stopped(tmp_path, "a"), 90, "the job was never paused")
    fail.touch()
    avail.write_text("10\n")  # room again, but ps cannot say whether the job is still there: it stays stopped, its record stays
    reads = snapshots(tmp_path)
    wait_until(lambda: snapshots(tmp_path) >= reads + 5, 30, "the watchdog did not tick five times while ps failed")  # its ticks, each 0.2 s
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
    script = (
        f"dir={lane}; floor=2; avail=1.0; sw=0; grew=0; . {ROOT}/tools/plat.sh; . {ROOT}/tools/lane-lib.sh; . {LANE_MEM}; "
        'job_pause 4242 "under the floor"; echo "pause=$?"; '
        'job_pause 4243 "under the floor"; echo "pause_none=$?"; '
        'job_resume 4242; echo "resume=$?"; cont_recorded 4242; echo "cont=$?"'
    )
    out = subprocess.run(["sh", "-c", script], env=e, capture_output=True, text=True)
    assert out.stdout.split() == ["pause=1", "pause_none=1", "resume=2", "cont=2"], out.stdout + out.stderr
    assert (lane / "paused" / "4242").read_text().startswith("1 0 a stop from before"), "the record was rewritten or dropped"
    assert not (lane / "memguard.log").exists() or "PAUSE" not in (lane / "memguard.log").read_text()
    assert not (lane / "paused" / "4243").exists()


def pid_shim(tmp: Path) -> tuple[str, Path]:
    """PATH with a ps that fails every single-pid read (`ps … -p PID`) while the returned flag file exists; the process-list reads work."""
    d = tmp / "pidshim"
    d.mkdir()
    fail = tmp / "pid_fail"
    shim = d / "ps"
    shim.write_text(f'#!/bin/sh\ncase "$*" in *\' -p \'*) [ ! -e {fail} ] || exit 1 ;; esac\nexec {shutil.which("ps")} "$@"\n')
    shim.chmod(0o755)
    return f"{d}:{os.environ['PATH']}", fail


def _stat(pid: int) -> str:
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def _stand_in() -> tuple[subprocess.Popen, int]:
    """A stand-in lane.sh (its pid is the lane's) with one child process: the job's process. Returns (the lane, the child's pid)."""
    lane = subprocess.Popen(["sh", "-c", "sleep 300 & wait"])

    def child() -> int:
        rows = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout.split()
        kids = [int(rows[i]) for i in range(0, len(rows), 2) if int(rows[i + 1]) == lane.pid]
        return kids[0] if kids else 0

    wait_until(lambda: child() != 0, 10, "the stand-in lane had no child")
    return lane, child()


def _kill_all(lane: subprocess.Popen, child: int) -> None:
    for pid in (child, lane.pid):
        subprocess.run(["kill", "-CONT", str(pid)], capture_output=True)
        subprocess.run(["kill", str(pid)], capture_output=True)
    lane.wait(10)


def test_a_stopped_tree_is_continued_when_only_the_single_pid_reads_fail(tmp_path):
    """The record's pids come from the one process snapshot: a per-pid ps that fails cannot strand the stopped job (finding 2)."""
    for live in (True, False):
        d = tmp_path / ("live" if live else "gone")
        d.mkdir()
        path, fail = pid_shim(d)
        lane_dir = d / "lane"
        lane, child = _stand_in()
        try:
            L = lane.pid
            register = f'echo "1 $(date +%s) $(plat_pstart {L})" >"$dir/jobs/{L}"' if live else "true"  # (a live lane.sh: its job entry)
            script = (
                f'dir={lane_dir}; floor=2; avail=50; sw=0; grew=0; mkdir -p "$dir/jobs"; . {ROOT}/tools/plat.sh; '
                f". {ROOT}/tools/lane-lib.sh; . {LANE_MEM}; {register}; "
                f'job_pause {L} "harness"; echo "pause=$?"; touch {fail}; job_resume {L}; echo "resume=$?"'
            )
            out = subprocess.run(["sh", "-c", script], env=os.environ | {"PATH": path}, capture_output=True, text=True, timeout=30)
            assert out.stdout.split() == ["pause=0", "resume=0"], out.stdout + out.stderr
            assert not _stat(child).startswith("T"), f"still stopped (live={live}): {_stat(child)}"
            assert not (lane_dir / "paused" / str(L)).exists(), "the record was dropped without being acted on"
        finally:
            _kill_all(lane, child)


def test_an_unrecorded_start_keeps_the_record_and_judges_nothing(tmp_path):
    """A recorded pid that is still there with no start time recorded cannot be told from a recycled pid: nothing is sent, the record stays, 2."""
    path, _fail = pid_shim(tmp_path)
    lane_dir = tmp_path / "lane"
    lane, child = _stand_in()
    try:
        L = lane.pid
        subprocess.run(["kill", "-STOP", str(child)], check=True)
        (lane_dir / "paused").mkdir(parents=True)
        (lane_dir / "paused" / str(L)).write_text(f"1 0 harness\n{L} 0\n{child} \n")
        script = f'dir={lane_dir}; floor=2; avail=50; sw=0; grew=0; . {ROOT}/tools/plat.sh; . {ROOT}/tools/lane-lib.sh; . {LANE_MEM}; job_resume {L}; echo "resume=$?"'
        out = subprocess.run(["sh", "-c", script], env=os.environ | {"PATH": path}, capture_output=True, text=True, timeout=30)
        assert out.stdout.split() == ["resume=2"], out.stdout + out.stderr
        assert (lane_dir / "paused" / str(L)).exists()
        assert _stat(child).startswith("T"), "a process with no recorded start was continued on a guess"
    finally:
        _kill_all(lane, child)


def test_a_process_list_that_stays_unreadable_exits_75_busy_naming_the_registered_jobs(tmp_path):
    """Finding 3: the admission waits SP2_LANE_PS_WAIT_S at most, then refuses like busy (exit 75), naming the pids it could not count."""
    path, fail = ps_shim(tmp_path)
    e = lane_env(tmp_path, 8, SP2_PLAT_AVAIL_GB="1000", SP2_LANE_GB="0.5", SP2_LANE_PS_WAIT_S="2", PATH=path)
    a = start(tmp_path, "a", e)
    (pid,) = job_pids(tmp_path)
    fail.touch()
    b = waiter(tmp_path, e, 1)  # a free slot and room, were the lane able to count its jobs
    assert b.wait(30) == 75, stderr(b)
    err = stderr(b)
    assert "refused (exit 75" in err and pid in err, err
    assert not (tmp_path / "ran1").exists()
    fail.unlink()
    (tmp_path / "go").touch()
    assert a.wait(15) == 0
