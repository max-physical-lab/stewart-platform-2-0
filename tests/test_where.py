"""tools/where.sh: lane slots free/total, available GB, load and cores, the running and waiting lane jobs; the other
machine over ssh, once, "unreachable" when ssh fails."""

import os
import shutil
import subprocess
from pathlib import Path

from tests.lane_harness import until
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end

ROOT = Path(__file__).resolve().parent.parent
WHERE = ROOT / "tools" / "where.sh"
LANE = ROOT / "tools" / "lane.sh"


def env(tmp: Path, **extra: str) -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith(("SP2_LANE", "SP2_PLAT", "SP2_LOCAL", "SP2_CLOUD"))}
    return e | {"SP2_LANE_DIR": str(tmp / "lane"), "SP2_LANE_OLD": str(tmp / "old"), "SP2_LANE_LEGACY": str(tmp / "heavy.lock"),
                "SP2_LANE_MAIN": "1", "SP2_LANE_GB": "0.5", "SP2_PLAT_AVAIL_GB": "5.5", "SP2_PLAT_SWAPPING": "0"} | extra


def total() -> int:
    ram = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) // 2**30
    return max(2 * (ram - 4), 2)


def ps_of(tmp: Path) -> dict:
    """A `ps` whose table is only this test's processes (the ones whose command names tmp): what the machine runs elsewhere
    (another session's lanes, a felix-run job) must not change the probe's answer."""
    shim = tmp / "psbin"
    shim.mkdir()
    (shim / "ps").write_text(f"#!/bin/sh\n{shutil.which('ps')} \"$@\" | grep -F '{tmp}/' || :\n")
    (shim / "ps").chmod(0o755)
    return {"PATH": f"{shim}:{os.environ['PATH']}"}


def test_the_probe_counts_slots_reads_memory_and_lists_the_lane_jobs(tmp_path):
    go = tmp_path / "go"
    e = env(tmp_path) | ps_of(tmp_path) | {"SP2_OSCAR_UNCAPPED": "1"}  # the slots are 2·(RAM−4) here, not the laptop's cap (total() says so too)
    job = subprocess.Popen(["sh", str(LANE), "2", "sh", "-c", f"touch {tmp_path}/up; while [ ! -e {go} ]; do sleep 0.05; done"],
                           env=e, stderr=subprocess.DEVNULL)
    until(tmp_path / "up", 20)
    try:
        out = subprocess.run(["sh", str(WHERE), "--probe"], env=e, capture_output=True, text=True, check=True).stdout.splitlines()
    finally:
        go.touch()
        job.wait(10)
    lane = out[0].split()
    assert lane[:5] == ["lane", str(total() - 2), str(total()), "5.5", lane[4]] and lane[6] == "2", out
    jobs = [ln.split() for ln in out if ln.startswith("job ")]
    # one job (the outermost lockf) with 2 slots: the shim shows only this test's processes, so the one row is its own job (the row's
    # command is cut at 90 characters and the stages.py wrapper made it longer: its text is not what is checked)
    assert len(jobs) == 1 and jobs[0][2] == "2", out


def test_the_other_machine_that_does_not_answer_is_reported_once_not_retried(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "ssh").write_text(f'#!/bin/sh\necho x >> {tmp_path}/ssh-calls\ncat >/dev/null\nexit 255\n')
    (fake / "ssh").chmod(0o755)
    r = subprocess.run(["sh", str(WHERE)], env=env(tmp_path) | {"PATH": f"{fake}:{os.environ['PATH']}"}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.count("unreachable") == 1 and "lane " in r.stdout, r.stdout
    assert (tmp_path / "ssh-calls").read_text().count("x") == 1  # asked once
