"""tools/lane-mem.sh: the lane charges a running job what it HOLDS (the larger of its declared slots and its measured RSS, a young one its
declared slots plus a ramp allowance), and a watchdog SIGSTOPs the newest job's tree when the machine runs out of memory or pages, SIGCONTs
it when there is room again, and touches nothing outside the lane. 2026-10-24: four jobs declared 2.5 GB, held 3.3 GB each, were admitted
on "available" and took oscar to load 128 and 8.9 GB of swap. The machine's memory, swap and RSS are driven through the SP2_PLAT_* overrides."""

import os
import shutil
import subprocess
import time
from functools import partial
from pathlib import Path

import pytest

from tests.waiting import wait_until
from tests.helpers import stderr
from tests.lane_harness import env as lane_env
from tests.waiting import path_appears

env = partial(
    lane_env, SP2_PLAT_AVAIL_GB="1000", SP2_PLAT_SWAPUSED_MB="0", SP2_LANE_GB="0.5", SP2_LANE_WATCH_TICK="0.2", SP2_LANE_SETTLE_S="3", SP2_LANE_WATCH_IDLE_S="2"
)  # the watchdog's look every 0.2 s, settle 3 s, idle 2 s: its tests count those

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"
WHERE = ROOT / "tools" / "where.sh"


def ps_probe(tmp: Path, fail: Path | None = None) -> str:
    """PATH with a ps that counts every process snapshot (`ps -axo pid=,ppid=…`, plat_procsnap) in <tmp>/ps_calls, and exits 1 while `fail`
    exists. One snapshot is one tick of the watchdog or one admission round, so the count is the loop's heartbeat (snapshots())."""
    d = tmp / "psprobe"
    d.mkdir()
    gate = f"[ ! -e {fail} ] || exit 1\n" if fail is not None else ""
    shim = d / "ps"
    shim.write_text(f'#!/bin/sh\ncase "$*" in *pid=,ppid=*) echo s >>{tmp / "ps_calls"} ;; esac\n{gate}exec {shutil.which("ps")} "$@"\n')
    shim.chmod(0o755)
    return f"{d}:{os.environ['PATH']}"


def snapshots(tmp: Path) -> int:
    """How many process snapshots the lane and its watchdog have taken under `tmp` (ps_probe)."""
    f = tmp / "ps_calls"
    return f.read_text().count("\n") if f.exists() else 0


def hold(tmp: Path, name: str) -> str:
    """A job that beats into a file until `go` appears: a stopped one stops beating."""
    return f"while [ ! -e {tmp}/go ]; do echo x >> {tmp}/hb_{name}; sleep 0.05; done"


def start(tmp: Path, name: str, e: dict, n: int = 1) -> subprocess.Popen[str]:
    p = subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", hold(tmp, name)], env=e, stderr=subprocess.PIPE, text=True)
    path_appears(tmp / f"hb_{name}", 20)
    return p


def job_pids(tmp: Path) -> set[str]:
    d = tmp / "lane" / "jobs"
    return {f.name for f in d.iterdir() if not f.name.startswith(".")} if d.exists() else set()


def states(tmp: Path, name: str) -> list[str]:
    """ps states of the processes of the job that beats into hb_<name> (its loop shell, `sleep` aside): by state, not by heartbeats, which a
    niced job on a loaded machine misses for seconds."""
    ps = subprocess.run(["ps", "-axo", "stat=,command="], capture_output=True, text=True).stdout.splitlines()
    rows = [ln.strip().partition(" ") for ln in ps]
    return [stat for stat, _, cmd in rows if cmd.strip().startswith("sh -c while") and f"{tmp}/hb_{name};" in cmd]


def log(tmp: Path) -> str:
    """memguard.log (an action is logged after it is done: wait for the line, not just the state)."""
    try:
        return (tmp / "lane" / "memguard.log").read_text()
    except FileNotFoundError:
        return ""


def stopped(tmp: Path, name: str) -> bool:
    return bool(states(tmp, name)) and all(s.startswith("T") for s in states(tmp, name))


def running(tmp: Path, name: str) -> bool:
    return bool(states(tmp, name)) and not any(s.startswith("T") for s in states(tmp, name))


def waiter(tmp: Path, e: dict, n: int) -> subprocess.Popen[str]:
    return subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", f"touch {tmp}/ran{n}"], env=e, stderr=subprocess.PIPE, text=True)


def test_an_under_declared_running_job_blocks_admission(tmp_path):
    """A declares 1 slot (0.5 GB) and holds 3 GB: 6 slots, 5 beyond the declared. 7 of 8 slots are free by the locks, 2 by the measure: a 3-slot
    job waits (and says why); A shrinks to 0.25 GB and it runs."""
    rss = tmp_path / "rss"
    rss.write_text("")
    e = env(tmp_path, 8, SP2_PLAT_RSS_FILE=str(rss))
    a = start(tmp_path, "a", e)
    (pid,) = job_pids(tmp_path)
    rss.write_text(f"{pid} 3145728\n")
    b = waiter(tmp_path, e, 3)
    time.sleep(3)
    assert b.poll() is None and not (tmp_path / "ran3").exists(), "admitted beside a job holding 3 GB under a 0.5 GB declaration"
    rss.write_text(f"{pid} 262144\n")
    assert b.wait(15) == 0 and (tmp_path / "ran3").exists()
    assert "counting 5 slots the running jobs hold beyond what they declared" in stderr(b)
    (tmp_path / "go").touch()
    assert a.wait(15) == 0


def test_a_young_job_is_charged_its_declared_size_plus_a_ramp_allowance(tmp_path):
    """A declares 4 slots and is 5 s old with a 3600 s ramp: charged 4 + 50 % = 6, so 2 of 8 slots are free to a newcomer (3 waits, 2 runs);
    a lane whose ramp is over (0) charges it 4 and the 3-slot job runs."""
    e = env(tmp_path, 8, SP2_LANE_RAMP_S="3600", SP2_LANE_GB="1")
    a = start(tmp_path, "a", e, 2)  # 2 × 1 GB = 4 slots
    wait_until(lambda: job_pids(tmp_path), 10, "a never registered")
    half = {"SP2_LANE_GB": "0.5"}
    assert waiter(tmp_path, e | half, 2).wait(15) == 0  # 4 free less the allowance's 2: room for 2 slots
    three = waiter(tmp_path, e | half, 3)
    time.sleep(3)
    assert three.poll() is None, "admitted into the slots the ramp allowance holds back"
    three.terminate()
    three.wait(10)
    old = waiter(tmp_path, e | half | {"SP2_LANE_RAMP_S": "0"}, 3)
    assert old.wait(15) == 0, stderr(old)  # the ramp over: 4 free, 3 fit
    (tmp_path / "go").touch()
    assert a.wait(15) == 0


def test_declared_memory_not_yet_held_comes_off_the_available(tmp_path):
    """A declares 2 GB and holds 0.5: it has 1.5 GB to grow into. With 3.9 GB available a 0.5 GB job would leave 3.9 − 1.5 − 0.5 = 1.9 under the
    2 GB floor and waits; at 4.0 it runs."""
    avail, rss = tmp_path / "avail", tmp_path / "rss"
    avail.write_text("100\n")
    rss.write_text("")
    e = env(tmp_path, 8, SP2_PLAT_AVAIL_GB="", SP2_PLAT_AVAIL_FILE=str(avail), SP2_PLAT_RSS_FILE=str(rss), SP2_LANE_FLOOR_GB="2")
    a = start(tmp_path, "a", e | {"SP2_LANE_GB": "1"}, 2)
    (pid,) = job_pids(tmp_path)
    rss.write_text(f"{pid} 524288\n")
    avail.write_text("3.9\n")
    b = waiter(tmp_path, e, 1)
    time.sleep(3)
    assert b.poll() is None, "admitted with the running job's 1.5 GB still to come"
    avail.write_text("4.0\n")
    assert b.wait(15) == 0, stderr(b)
    (tmp_path / "go").touch()
    assert a.wait(15) == 0


def test_the_watchdog_pauses_the_newest_job_resumes_it_and_touches_nothing_else(tmp_path):
    """Two lane jobs and an outsider. Available memory under the floor: the newest job's tree is stopped (the older and the outsider keep
    running; where.sh says PAUSED and why); a stale registry entry naming the outsider is dropped, not obeyed. Its pages go to the compressor
    (RSS 1 GB at the stop, 0.25 now): it stays stopped until the available is the floor + the 0.75 GB that must come back, then continues.
    Every action is in memguard.log."""
    avail, rss = tmp_path / "avail", tmp_path / "rss"
    avail.write_text("10\n")
    rss.write_text("")
    e = env(tmp_path, 8, SP2_PLAT_AVAIL_GB="", SP2_PLAT_AVAIL_FILE=str(avail), SP2_PLAT_RSS_FILE=str(rss), SP2_LANE_FLOOR_GB="2")
    outsider = subprocess.Popen(["sh", "-c", f"while [ ! -e {tmp_path}/go ]; do echo x >> {tmp_path}/hb_out; sleep 0.05; done"])
    jobs = tmp_path / "lane" / "jobs"
    a = start(tmp_path, "a", e)
    b = start(tmp_path, "b", e)
    pids = sorted(job_pids(tmp_path), key=lambda p: float((jobs / p).read_text().split()[1]))
    assert len(pids) == 2
    pid_b = pids[1]  # admitted last
    (jobs / str(outsider.pid)).write_text("1 0 Mon_Jan__1_00:00:00_2001\n")  # a lane job that is not (a recycled pid)
    rss.write_text(f"{pid_b} 1048576\n")
    path_appears(tmp_path / "hb_out", 10)
    avail.write_text("1.0\n")
    wait_until(lambda: stopped(tmp_path, "b"), 90, "the newest job was never stopped")
    avail.write_text("2.5\n")  # over the floor: no second stop (the settle is 3 s, the machine already recovered)
    assert running(tmp_path, "a") and running(tmp_path, "out"), "the older job or the outsider was stopped"
    probe = subprocess.run(["sh", str(WHERE), "--probe"], env=e, capture_output=True, text=True).stdout
    assert any(ln.startswith("paused") and "under the 2 GB floor" in ln for ln in probe.splitlines()), probe
    rss.write_text(f"{pid_b} 262144\n")  # compressed while stopped: 0.75 GB to fault back
    time.sleep(4.5)  # past the settle: 2.5 < 2 + 0.75, still stopped
    assert stopped(tmp_path, "b"), "resumed with less than the floor plus what must be faulted back available"
    avail.write_text("2.8\n")
    wait_until(lambda: running(tmp_path, "b"), 90, "never resumed")
    wait_until(lambda: f"RESUME job={pid_b}" in log(tmp_path), 90, "the resume was never logged")
    assert f"PAUSE job={pid_b}" in log(tmp_path) and "PAUSE job=" + pids[0] not in log(tmp_path), log(tmp_path)
    assert not (jobs / str(outsider.pid)).exists() and outsider.poll() is None
    (tmp_path / "go").touch()
    assert a.wait(15) == b.wait(15) == outsider.wait(15) == 0


@pytest.mark.parametrize(("name", "extra", "why"), [("pages", {}, "pages"), ("swap grew", {"SP2_LANE_SWAPWIN_S": "4"}, "swap grew")])
def test_the_watchdog_pauses_on_paging_and_on_swap_growth(tmp_path, name, extra, why):
    """Plenty of available memory, yet the machine pages (swap-out rate), or the swap used grew 512 MB within the window: the job stops."""
    swapping, used = tmp_path / "swapping", tmp_path / "used"
    swapping.write_text("0\n")
    used.write_text("100\n")
    e = env(tmp_path, 4, SP2_PLAT_SWAPPING_FILE=str(swapping), SP2_PLAT_SWAPUSED_FILE=str(used)) | extra | {"PATH": ps_probe(tmp_path)}
    a = start(tmp_path, "a", e)
    # 12 watchdog ticks (0.2 s each: 2.4 s) of 100 MB samples, past the half window (2 s of a 4 s window) the swap growth needs
    wait_until(lambda: snapshots(tmp_path) >= 12, 30, "the watchdog did not tick 12 times on a quiet machine")
    assert running(tmp_path, "a")
    swapping.write_text("1\n") if name == "pages" else used.write_text("1500\n")
    wait_until(lambda: stopped(tmp_path, "a"), 90, f"not stopped on {name}")
    wait_until(lambda: why in log(tmp_path), 90, f"the stop on {name} was never logged")
    swapping.write_text("0\n")
    wait_until(lambda: running(tmp_path, "a"), 90, "never resumed once the machine was quiet")  # (the window slides past the jump)
    (tmp_path / "go").touch()
    assert a.wait(15) == 0


def test_a_stopped_job_is_released_when_its_lane_is_gone_or_the_watchdog_ends(tmp_path):
    """lane.sh killed (-9) while its job is stopped: the job's processes stay stopped, orphaned; the watchdog continues the ones it recorded
    (pid and start time). Then the other job is stopped and the watchdog itself ends: it continues that one on the way out."""
    avail = tmp_path / "avail"
    avail.write_text("10\n")
    e = env(tmp_path, 8, SP2_PLAT_AVAIL_GB="", SP2_PLAT_AVAIL_FILE=str(avail), SP2_LANE_FLOOR_GB="2", SP2_LANE_SETTLE_S="4")
    a = start(tmp_path, "a", e)
    b = start(tmp_path, "b", e)
    avail.write_text("1.0\n")
    wait_until(lambda: stopped(tmp_path, "b"), 90, "the newest job was never stopped")
    avail.write_text("10\n")
    b.kill()  # SIGKILL: no trap runs, the job's tree is orphaned, stopped
    wait_until(lambda: running(tmp_path, "b"), 90, "an orphaned stopped job stayed stopped")
    wait_until(lambda: "its lane.sh is gone" in log(tmp_path), 90, "the release was never logged")
    avail.write_text("1.0\n")
    wait_until(lambda: stopped(tmp_path, "a"), 90, "the remaining job was never stopped")
    os.kill(int((tmp_path / "lane" / "memguard.pid").read_text()), 15)
    wait_until(lambda: running(tmp_path, "a"), 90, "the watchdog ended with a job stopped")
    (tmp_path / "go").touch()
    assert a.wait(15) == 0


def stop_b(tmp: Path, e: dict, avail: Path, rss: Path, rss_now: int) -> tuple[subprocess.Popen[str], subprocess.Popen[str], str]:
    """Jobs a and b; b (1 GB resident at the stop) is stopped by an available of 1.0 under the 2 GB floor; then b's RSS reads rss_now KB."""
    a = start(tmp, "a", e)
    b = start(tmp, "b", e)
    jobs = tmp / "lane" / "jobs"
    pid_b = sorted(job_pids(tmp), key=lambda p: float((jobs / p).read_text().split()[1]))[1]
    rss.write_text(f"{pid_b} 1048576\n")
    avail.write_text("1.0\n")
    wait_until(lambda: stopped(tmp, "b"), 90, "the newest job was never stopped")
    rss.write_text(f"{pid_b} {rss_now}\n")
    return a, b, pid_b


def test_a_resident_stopped_job_resumes_at_the_floor(tmp_path):
    """plat_availgb excludes a stopped job's own resident pages: with b resident (RSS now = RSS at the stop, 1 GB) nothing has to be faulted back,
    so 2.1 GB available (floor 2) continues it. (The old rule wanted floor + 1 GB: 3 GB free, never under steady outside pressure.)"""
    avail, rss = tmp_path / "avail", tmp_path / "rss"
    avail.write_text("10\n")
    rss.write_text("")
    e = env(tmp_path, 8, SP2_PLAT_AVAIL_GB="", SP2_PLAT_AVAIL_FILE=str(avail), SP2_PLAT_RSS_FILE=str(rss), SP2_LANE_FLOOR_GB="2")
    a, b, pid_b = stop_b(tmp_path, e, avail, rss, 1048576)
    avail.write_text("2.1\n")
    wait_until(lambda: running(tmp_path, "b"), 90, "a resident stopped job stayed stopped with the floor available")
    wait_until(lambda: f"RESUME job={pid_b}" in log(tmp_path), 90, "the resume was never logged")
    (tmp_path / "go").touch()
    assert a.wait(15) == b.wait(15) == 0


def test_a_stopped_job_resumes_after_the_maximum_pause_once_the_floor_is_there(tmp_path):
    """b's pages were all compressed (1 GB to fault back): 2.5 GB available is under floor + 1, so it stays stopped; past SP2_LANE_MAXPAUSE_S
    (10 s) the floor alone continues it, and the log says it was the maximum."""
    avail, rss = tmp_path / "avail", tmp_path / "rss"
    avail.write_text("10\n")
    rss.write_text("")
    e = env(tmp_path, 8, SP2_PLAT_AVAIL_GB="", SP2_PLAT_AVAIL_FILE=str(avail), SP2_PLAT_RSS_FILE=str(rss), SP2_LANE_FLOOR_GB="2", SP2_LANE_MAXPAUSE_S="10")
    a, b, pid_b = stop_b(tmp_path, e, avail, rss, 0)
    t0 = time.monotonic()
    avail.write_text("2.5\n")
    time.sleep(4.5)  # past the settle, before the maximum
    assert stopped(tmp_path, "b"), "resumed before the maximum pause with 1 GB to fault back and under floor + 1"
    wait_until(lambda: running(tmp_path, "b"), 90, "still stopped past the maximum pause")
    assert time.monotonic() - t0 >= 3, "resumed before the maximum pause"
    wait_until(lambda: f"RESUME job={pid_b}" in log(tmp_path) and "maximum" in log(tmp_path), 90, "the resume was never logged")
    (tmp_path / "go").touch()
    assert a.wait(15) == b.wait(15) == 0
