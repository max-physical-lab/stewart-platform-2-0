"""tools/lane.sh admission and its neighbours (tools/lane-mem.sh, tools/where.sh): the post-merge review of the memory accounting. Two waiters
that each fit must not both be admitted; where.sh lists several stopped jobs; a stale copy of any of the three files hands over to main."""

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests.lane_harness import lockf_shim
from tests.test_lane_mem_watchdog import LANE, ROOT, WHERE, env, hold, job_pids
from tests.waiting import wait_until

TOOLS = ROOT / "tools"


def shims(tmp: Path) -> str:
    """PATH with a sysctl and a vm_stat that report a quiet machine: plat_swapping (SP2_PLAT_OS=darwin) then does what it does in life, sleep 1 s
    between its two reads, which is the window between a waiter's scan and its admission."""
    d = tmp / "shims"
    d.mkdir()
    (d / "sysctl").write_text("#!/bin/sh\necho 1\n")
    (d / "vm_stat").write_text("#!/bin/sh\necho 'Swapouts: 0.'\n")
    lockf_shim(d)  # SP2_PLAT_OS=darwin makes the lane name lockf(1)
    for f in d.iterdir():
        f.chmod(0o755)
    return f"{d}:{os.environ['PATH']}"


def test_two_waiters_that_each_fit_are_not_both_admitted(tmp_path):
    """8 slots, two 1-slot jobs: each fits the slots, and 2.7 GB available less its 0.5 GB stays over the 2 GB floor; both together would not
    (the first's 0.5 GB is charged, not held yet). Started together, one runs and the other waits for it: without the admission lock both
    scanned, both slept in plat_swapping, both passed."""
    e = env(
        tmp_path, 8, SP2_PLAT_AVAIL_GB="2.7", SP2_PLAT_SWAPPING="", SP2_PLAT_OS="darwin", SP2_LANE_FLOOR_GB="2", SP2_LANE_GB="0.5", PATH=shims(tmp_path)
    )  # (0.5 GB a process: lane.sh's default is 1 GB when the checkout has plant/visual.py, which fits nothing here)
    ps, errs_f = [], {}
    for n in "ab":  # (stderr to a file: the waiter's own scan says it waited, and that is what is waited for below)
        errs_f[n] = tmp_path / f"err_{n}"
        with errs_f[n].open("w") as fh:
            ps.append(subprocess.Popen(["sh", str(LANE), "1", "sh", "-c", hold(tmp_path, n)], env=e, stderr=fh, text=True))
    wait_until(lambda: any((tmp_path / f"hb_{n}").exists() for n in "ab"), 30, "no job was admitted")
    waiting = next(n for n in "ab" if not (tmp_path / f"hb_{n}").exists())
    # the waiter's scan has run with the first job's 0.5 GB charged, and refused it for memory: the lock admitted nobody else since
    wait_until(lambda: "waiting for memory" in errs_f[waiting].read_text(), 30, f"the waiter {waiting} to scan and wait for memory")
    assert len(job_pids(tmp_path)) == 1 and sum((tmp_path / f"hb_{n}").exists() for n in "ab") == 1, "both waiters were admitted"
    (tmp_path / "go").touch()
    assert [p.wait(30) for p in ps] == [0, 0]
    errs = [errs_f[n].read_text() for n in "ab"]  # (the second's loop sees `go` at once: it was admitted when the first was done, and said why it waited)
    assert all("slots (1 × 0.5 GB) after" in x for x in errs) and sum("waiting for memory" in x for x in errs) == 1, errs


def test_a_job_admitted_but_not_yet_holding_its_slot_keeps_it(tmp_path):
    """1 slot, memory to spare, two 1-slot jobs: the first is registered inside the admit lock and takes its slot after it (its lockf chain). A
    lockf that waits 1.5 s before locking (the slot chain only: its -t 1) holds that window open. The second must count the registered job's slot
    as taken and wait, not be admitted and race for the lock (#83: scan counted only free locks; on Linux the flock shim's window admitted both)."""
    path = shims(tmp_path)
    slow = tmp_path / "shims" / "lockf"
    real = "/usr/bin/lockf" if Path("/usr/bin/lockf").exists() else None
    then = f'exec {real} "$@"' if real else f'SP2_PLAT_OS=linux exec sh "{TOOLS / "lockf.sh"}" "$@"'
    slow.write_text(f'#!/bin/sh\ncase " $* " in *" -t 1 "*) sleep 1.5 ;; esac\n{then}\n')
    slow.chmod(0o755)
    e = env(tmp_path, 1, SP2_PLAT_AVAIL_GB="10", SP2_PLAT_SWAPPING="", SP2_PLAT_OS="darwin", SP2_LANE_FLOOR_GB="2", SP2_LANE_GB="0.5", PATH=path)
    ps, errs_f = [], {}
    for n in "ab":
        errs_f[n] = tmp_path / f"err_{n}"
        with errs_f[n].open("w") as fh:
            ps.append(subprocess.Popen(["sh", str(LANE), "1", "sh", "-c", hold(tmp_path, n)], env=e, stderr=fh, text=True))
    try:
        wait_until(lambda: any((tmp_path / f"hb_{n}").exists() for n in "ab"), 30, "no job was admitted")
        running = next(n for n in "ab" if (tmp_path / f"hb_{n}").exists())
        waiting = "b" if running == "a" else "a"
        wait_until(lambda: "waiting for 1 of 1 slots" in errs_f[waiting].read_text(), 30, f"the waiter {waiting} to wait for the slot")
        time.sleep(2)  # (a waiter round: an admission in the window would have said so by now)
        assert "slots (1 × 0.5 GB) after" not in errs_f[waiting].read_text(), ("the waiter was admitted beside the running job", errs_f[waiting].read_text())
        (tmp_path / "go").touch()
        assert [p.wait(30) for p in ps] == [0, 0]
    finally:
        for p in ps:
            p.kill()


def test_where_lists_every_stopped_job(tmp_path):
    """Two jobs' lockf chains, each under a lane.sh pid with a paused/<pid> record: both rows print (BSD awk -v refused the newline of two
    records and where.sh printed no job at all)."""
    lane = tmp_path / "lane"
    (lane / "paused").mkdir(parents=True)
    e = env(tmp_path, 8)
    for i in range(2):  # (a script, not sh -c: the parent's own command line must not hold the lockf text, or the lockf reads as nested)
        (tmp_path / f"job{i}.sh").write_text(f"sh {ROOT}/tools/lockf.sh -k -s -t 1 {lane}/{i}.lock sleep 20.5\n:\n")
    shells = [subprocess.Popen(["sh", str(tmp_path / f"job{i}.sh")], env=e) for i in range(2)]
    try:
        for s, why in zip(shells, ("available 1.0 GB under the 2 GB floor", "the machine pages"), strict=True):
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
        subprocess.run(["pkill", "-f", f"{lane}/"], check=False)  # (the lock helper runs as lockf on Darwin, flock on Linux: the lane path names the jobs)
        subprocess.run(["pkill", "-f", "sleep 20.5"], check=False)


# lane.sh and the files it sources: tools/lane.sh's own hand-over list, read from it (a file it starts sourcing is covered here at once)
_HANDOVER = re.search(r"for _f in ([^;]+); do", (TOOLS / "lane.sh").read_text())
assert _HANDOVER, "tools/lane.sh's hand-over loop (for _f in ...; do) not found"
SOURCED = tuple(_HANDOVER.group(1).split())
_SOURCING = re.compile(r'^\s*\. "\$\(dirname "\$0"\)/([^"]+)"', re.M)  # `. "$(dirname "$0")/<file>"`, a line that sources a file beside it


def test_every_file_the_lane_sources_is_in_the_hand_over_loop():
    """Each sourcing line of lane.sh, lane-mem.sh and lane-lib.sh names a file in lane.sh's hand-over loop, so a stale copy of any of them
    hands the job over to main (test_a_stale_copy_of_any_file_the_lane_runs_hands_over_to_main runs the loop's list)."""
    sourced = {f for name in ("lane.sh", "lane-mem.sh", "lane-lib.sh") for f in _SOURCING.findall((TOOLS / name).read_text())}
    assert {"plat.sh", "lane-lib.sh", "lane-mem.sh"} <= sourced, sorted(sourced)
    assert sourced <= set(SOURCED), f"sourced but not in the hand-over loop: {sorted(sourced - set(SOURCED))}"


@pytest.mark.parametrize("stale", [*SOURCED, None])
def test_a_stale_copy_of_any_file_the_lane_runs_hands_over_to_main(tmp_path, stale):
    """A branch's tools/ beside main's: each file marks which lane.sh ran. Any of lane.sh and the files it sources differing from main's
    hands the job over to main's lane.sh, saying so; identical copies run where they are."""
    mark = tmp_path / "mark"
    main, branch = tmp_path / "project" / "max-physical-lab" / "stewart-platform-2-0" / "tools", tmp_path / "branch"
    for d in (main, branch):
        d.mkdir(parents=True)
        for f in SOURCED:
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
    said = f"lane: {stale} differs from the main checkout's; running {main / 'lane.sh'}"
    assert (said in r.stderr) == (stale is not None), r.stderr  # the hand-over is said, never silent (issue #314)
