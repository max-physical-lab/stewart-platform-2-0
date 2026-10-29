"""tools/lane.sh admission and its neighbours (tools/lane-mem.sh, tools/where.sh): the post-merge review of the memory accounting. Two waiters
that each fit must not both be admitted; where.sh lists several stopped jobs; a stale copy of any of the three files hands over to main."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests.lane_harness import stderr
from tests.test_lane_watch import LANE, ROOT, WHERE, env, hold, job_pids, wait_for

TOOLS = ROOT / "tools"


def shims(tmp: Path) -> str:
    """PATH with a sysctl and a vm_stat that report a quiet machine: plat_swapping (SP2_PLAT_OS=darwin) then does what it does in life, sleep 1 s
    between its two reads, which is the window between a waiter's scan and its admission."""
    d = tmp / "shims"
    d.mkdir()
    (d / "sysctl").write_text("#!/bin/sh\necho 1\n")
    (d / "vm_stat").write_text("#!/bin/sh\necho 'Swapouts: 0.'\n")
    for f in d.iterdir():
        f.chmod(0o755)
    return f"{d}:{os.environ['PATH']}"


def test_two_waiters_that_each_fit_are_not_both_admitted(tmp_path):
    """8 slots, two 1-slot jobs: each fits the slots, and 2.7 GB available less its 0.5 GB stays over the 2 GB floor; both together would not
    (the first's 0.5 GB is charged, not held yet). Started together, one runs and the other waits for it: without the admission lock both
    scanned, both slept in plat_swapping, both passed."""
    e = env(tmp_path, 8, SP2_PLAT_AVAIL_GB="2.7", SP2_PLAT_SWAPPING="", SP2_PLAT_OS="darwin", SP2_LANE_FLOOR_GB="2", PATH=shims(tmp_path))
    ps = [subprocess.Popen(["sh", str(LANE), "1", "sh", "-c", hold(tmp_path, n)], env=e, stderr=subprocess.PIPE, text=True) for n in "ab"]
    wait_for(lambda: any((tmp_path / f"hb_{n}").exists() for n in "ab"), 30, "no job was admitted")
    time.sleep(5)
    assert len(job_pids(tmp_path)) == 1 and sum((tmp_path / f"hb_{n}").exists() for n in "ab") == 1, "both waiters were admitted"
    (tmp_path / "go").touch()
    assert [p.wait(30) for p in ps] == [0, 0]
    errs = [stderr(p) for p in ps]  # (the second's loop sees `go` at once: it was admitted when the first was done, and said why it waited)
    assert all("slots (1 × 0.5 GB) after" in x for x in errs) and sum("waiting for memory" in x for x in errs) == 1, errs


def test_where_lists_every_stopped_job(tmp_path):
    """Two jobs' lockf chains, each under a lane.sh pid with a paused/<pid> record: both rows print (BSD awk -v refused the newline of two
    records and where.sh printed no job at all)."""
    lane = tmp_path / "lane"
    (lane / "paused").mkdir(parents=True)
    e = env(tmp_path, 8)
    for i in range(2):  # (a script, not sh -c: the parent's own command line must not hold the lockf text, or the lockf reads as nested)
        (tmp_path / f"job{i}.sh").write_text(f"lockf -k -s -t 1 {lane}/{i}.lock sleep 20.5\n:\n")
    shells = [subprocess.Popen(["sh", str(tmp_path / f"job{i}.sh")], env=e) for i in range(2)]
    try:
        for s, why in zip(shells, ("available 1.0 GB under the 2 GB floor", "the machine pages")):
            (lane / "paused" / str(s.pid)).write_text(f"1 1048576 {why}\n{s.pid} x\n")
        out: list[str] = []
        end = time.monotonic() + 20
        while time.monotonic() < end and len(out) < 4:
            out = subprocess.run(["sh", str(WHERE), "--probe"], env=e, capture_output=True, text=True).stdout.splitlines()
            out = [ln for ln in out if ln.startswith(("job", "paused"))]
            time.sleep(0.2)
        assert sorted(ln.split()[0] for ln in out) == ["job", "job", "paused", "paused"], out
        assert any("under the 2 GB floor" in ln for ln in out) and any("the machine pages" in ln for ln in out), out
    finally:
        for s in shells:
            s.kill()
        subprocess.run(["pkill", "-f", f"lockf -k -s -t 1 {lane}/"], check=False)
        subprocess.run(["pkill", "-f", "sleep 20.5"], check=False)


def test_memguard_without_accounting_exits_cleanly(tmp_path):
    """On the AWS box's lane (no lane-mem.sh) `--memguard` has nothing to watch: exit 0, not the usage error."""
    e = env(tmp_path, 4, SP2_ON_BOX="1", SP2_LANE_CPU="1")
    assert subprocess.run(["sh", str(LANE), "--memguard"], env=e, capture_output=True, text=True).returncode == 0


@pytest.mark.parametrize("stale", ["lane.sh", "lane-mem.sh", "plat.sh", None])
def test_a_stale_copy_of_any_of_the_three_files_hands_over_to_main(tmp_path, stale):
    """A branch's tools/ beside main's: each file marks which lane.sh ran. Any of lane.sh, lane-mem.sh, plat.sh differing from main's hands
    the job over to main's lane.sh; identical copies run where they are."""
    mark = tmp_path / "mark"
    main, branch = tmp_path / "project" / "max-physical-lab" / "stewart-platform-2-0" / "tools", tmp_path / "branch"
    for d in (main, branch):
        d.mkdir(parents=True)
        for f in ("lane.sh", "lane-mem.sh", "plat.sh"):
            shutil.copy(TOOLS / f, d / f)
        text = (d / "lane.sh").read_text().replace("set -u\n", f'set -u\necho "$0" >> {mark}\n', 1)
        (d / "lane.sh").write_text(text)
    if stale:
        with (branch / stale).open("a") as f:
            f.write("# a stale copy\n")
    e = {k: v for k, v in env(tmp_path, 4).items() if k != "SP2_LANE_MAIN"} | {"HOME": str(tmp_path)}
    r = subprocess.run(["sh", str(branch / "lane.sh"), "1", "true"], env=e, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    ran = mark.read_text().split()
    assert (str(main / "lane.sh") in ran) == (stale is not None), ran
    assert ran[0] == str(branch / "lane.sh")
