"""tools/lane-mem.sh: the lane charges a running job what it HOLDS (the larger of its declared slots and its measured RSS, a young one its
declared slots plus a ramp allowance), and a watchdog SIGSTOPs the newest job's tree when the machine runs out of memory or pages, SIGCONTs
it when there is room again, and touches nothing outside the lane. 2026-10-24: four jobs declared 2.5 GB, held 3.3 GB each, were admitted
on "available" and took oscar to load 128 and 8.9 GB of swap. The machine's memory, swap and RSS are driven through the SP2_PLAT_* overrides."""

import os
import subprocess
import time
from pathlib import Path

import pytest

from tests.lane_harness import stderr, until

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"
WHERE = ROOT / "tools" / "where.sh"


def env(tmp: Path, slots: int, **extra: str) -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith(("SP2_LANE", "SP2_CLOUD", "SP2_PLAT", "SP2_LOCAL"))}
    return e | {"SP2_LANE_MAIN": "1", "SP2_LANE_DIR": str(tmp / "lane"), "SP2_LANE_OLD": str(tmp / "old"), "SP2_LANE_LEGACY": str(tmp / "heavy.lock"),
                "SP2_LANE_SLOTS": str(slots), "SP2_LANE_GB": "0.5", "SP2_LANE_GUARD_TICK": "0.1", "SP2_LANE_RAMP_S": "0",
                "SP2_PLAT_AVAIL_GB": "1000", "SP2_PLAT_SWAPPING": "0", "SP2_PLAT_SWAPUSED_MB": "0",
                "SP2_LANE_WATCH_TICK": "0.2", "SP2_LANE_SETTLE_S": "3", "SP2_LANE_WATCH_IDLE_S": "2"} | extra


def hold(tmp: Path, name: str) -> str:
    """A job that beats into a file until `go` appears: a stopped one stops beating."""
    return f"while [ ! -e {tmp}/go ]; do echo x >> {tmp}/hb_{name}; sleep 0.05; done"


def start(tmp: Path, name: str, e: dict, n: int = 1) -> subprocess.Popen[str]:
    p = subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", hold(tmp, name)], env=e, stderr=subprocess.PIPE, text=True)
    until(tmp / f"hb_{name}", 20)
    return p


def job_pids(tmp: Path) -> set[str]:
    d = tmp / "lane" / "jobs"
    return {f.name for f in d.iterdir() if not f.name.startswith(".")} if d.exists() else set()


def wait_for(cond, timeout: float, what: str) -> None:
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, what
        time.sleep(0.1)


def stalled(p: Path, gap: float = 0.7) -> bool:
    n = p.stat().st_size
    time.sleep(gap)
    return p.stat().st_size == n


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
    wait_for(lambda: job_pids(tmp_path), 10, "a never registered")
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
    running; where.sh says PAUSED and why); a stale registry entry naming the outsider is dropped, not obeyed. At the floor it stays
    stopped; at floor + its RSS it continues. Every action is in memguard.log."""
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
    until(tmp_path / "hb_out", 10)
    avail.write_text("1.0\n")
    wait_for(lambda: stalled(tmp_path / "hb_b"), 30, "the newest job was never stopped")
    avail.write_text("2.5\n")  # over the floor: no second stop (the settle is 3 s, the machine already recovered)
    assert not stalled(tmp_path / "hb_a", 0.5) and not stalled(tmp_path / "hb_out", 0.5), "the older job or the outsider was stopped"
    probe = subprocess.run(["sh", str(WHERE), "--probe"], env=e, capture_output=True, text=True).stdout
    assert any(ln.startswith("paused") and "under the 2 GB floor" in ln for ln in probe.splitlines()), probe
    time.sleep(4.5)  # past the settle: 2.5 < 2 + 1 (its RSS), still stopped
    assert stalled(tmp_path / "hb_b"), "resumed with less than the floor plus its RSS available"
    avail.write_text("3.5\n")
    wait_for(lambda: not stalled(tmp_path / "hb_b", 0.5), 30, "never resumed")
    log = (tmp_path / "lane" / "memguard.log").read_text()
    assert f"PAUSE job={pid_b}" in log and f"RESUME job={pid_b}" in log and "PAUSE job=" + pids[0] not in log, log
    assert not (jobs / str(outsider.pid)).exists() and outsider.poll() is None
    (tmp_path / "go").touch()
    assert a.wait(15) == b.wait(15) == outsider.wait(15) == 0


@pytest.mark.parametrize(("name", "extra", "why"), [
    ("pages", {}, "pages"),
    ("swap grew", {"SP2_LANE_SWAPWIN_S": "2"}, "swap grew")])
def test_the_watchdog_pauses_on_paging_and_on_swap_growth(tmp_path, name, extra, why):
    """Plenty of available memory, yet the machine pages (swap-out rate), or the swap used grew 512 MB within the window: the job stops."""
    swapping, used = tmp_path / "swapping", tmp_path / "used"
    swapping.write_text("0\n")
    used.write_text("100\n")
    e = env(tmp_path, 4, SP2_PLAT_SWAPPING_FILE=str(swapping), SP2_PLAT_SWAPUSED_FILE=str(used)) | extra
    a = start(tmp_path, "a", e)
    time.sleep(1.5)  # a window of samples at 100 MB
    assert not stalled(tmp_path / "hb_a", 0.5)
    swapping.write_text("1\n") if name == "pages" else used.write_text("1500\n")
    wait_for(lambda: stalled(tmp_path / "hb_a"), 30, f"not stopped on {name}")
    assert why in (tmp_path / "lane" / "memguard.log").read_text()
    swapping.write_text("0\n")
    used.write_text("1500\n")
    wait_for(lambda: not stalled(tmp_path / "hb_a", 0.5), 40, "never resumed once the machine was quiet")  # (the window slides past the jump)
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
    wait_for(lambda: stalled(tmp_path / "hb_b"), 30, "the newest job was never stopped")
    avail.write_text("10\n")
    b.kill()  # SIGKILL: no trap runs, the job's tree is orphaned, stopped
    wait_for(lambda: not stalled(tmp_path / "hb_b", 0.5), 30, "an orphaned stopped job stayed stopped")
    assert "its lane.sh is gone" in (tmp_path / "lane" / "memguard.log").read_text()
    avail.write_text("1.0\n")
    wait_for(lambda: stalled(tmp_path / "hb_a"), 30, "the remaining job was never stopped")
    os.kill(int((tmp_path / "lane" / "memguard.pid").read_text()), 15)
    wait_for(lambda: not stalled(tmp_path / "hb_a", 0.5), 30, "the watchdog ended with a job stopped")
    (tmp_path / "go").touch()
    assert a.wait(15) == 0
