"""labctl's OVER flag (#133): a job whose process tree forks is judged by its unique memory (each page once), not by the sum of its processes' RSS
(a page a child shares with its parent is in both RSS figures). Admission keeps the RSS sum (the safe side)."""

import subprocess
import sys
import time
from pathlib import Path

from tests.lane_harness import env as lane_env
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end
from tests.waiting import wait_until

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from labctl_hosts import over_declared, parse_report  # pyright: ignore[reportMissingImports]  (tools/ is on sys.path above)

GB_KB = 1048576


def test_the_flag_reads_unique_memory_when_the_report_has_it():
    """unique_kb is the measure; the RSS sum (rss_kb) is what admission charges, and is not what the flag reads."""
    forked = {"slots": 2, "rss_kb": int(2.5 * GB_KB), "unique_kb": int(0.4 * GB_KB)}  # 1 GB declared
    assert not over_declared(forked)
    assert over_declared({"slots": 2, "rss_kb": int(1.5 * GB_KB), "unique_kb": int(1.5 * GB_KB)})  # really over: unique past the declaration
    assert over_declared({"slots": 2, "rss_kb": int(1.5 * GB_KB)})  # no unique figure: the RSS stands in


def test_a_forking_job_is_not_flagged_over_on_its_shared_pages(tmp_path):
    """A real parent with two forked children, as the lane sees them: the RSS fixture says the parent alone is 2.5 GB (a shared working set
    counted in each process), the footprint fixture says the tree holds 0.4 GB. The report's unique_kb is the footprint sum, the flag stays off."""
    parent = subprocess.Popen(["sh", "-c", "sleep 60 & sleep 60"])

    def children() -> list[int]:
        return [int(p) for p in subprocess.run(["pgrep", "-P", str(parent.pid)], capture_output=True, text=True).stdout.split()]

    kids: list[int] = []
    try:
        wait_until(lambda: len(children()) == 2, 30, "the parent's two children")
        kids.extend(children())
        pstart = subprocess.run(["sh", "-c", f". {ROOT}/tools/plat.sh; plat_pstart {parent.pid}"], capture_output=True, text=True).stdout.strip()
        e = lane_env(tmp_path, slots=8, SP2_PLAT_SWAPUSED_MB="0", SP2_PLAT_AVAIL_GB="100")
        rss, foot = tmp_path / "rss", tmp_path / "foot"
        rss.write_text(f"{parent.pid} {int(2.5 * GB_KB)}\n")  # (a pid given here is the tree's figure as given)
        foot.write_text(f"{parent.pid} {int(0.3 * GB_KB)}\n" + "".join(f"{k} 300\n" for k in kids))
        jobs = tmp_path / "lane" / "jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / str(parent.pid)).write_text(f"2 {int(time.time())} {pstart}\n")
        e |= {"SP2_PLAT_RSS_FILE": str(rss), "SP2_PLAT_FOOT_FILE": str(foot)}
        out = subprocess.run(["sh", str(ROOT / "tools" / "lane.sh"), "--report"], env=e, capture_output=True, text=True, timeout=60).stdout
        job = [j for j in parse_report(out)["jobs"] if j["pid"] == parent.pid]
        assert len(job) == 1, out
        j = job[0]
        assert j["rss_kb"] == int(2.5 * GB_KB) and j["unique_kb"] == int(0.3 * GB_KB) + 600, j
        assert not over_declared(j), j
    finally:
        for pid in [parent.pid, *kids]:
            subprocess.run(["kill", str(pid)], check=False)
        parent.wait(30)
