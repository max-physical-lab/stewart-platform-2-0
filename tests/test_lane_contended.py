"""A lane whose admit lock is contended says so (lane.sh admit_contended): after SP2_LANE_CONTENDED_S of silent retries it names the holders
of admit.lock, and it repeats every SP2_LANE_CONTENDED_EVERY_S. Here a process holds the lock for the whole test; the lane's job never starts."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end
from tests.test_lane_room import env as lane_env

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"


def test_a_contended_admit_lock_names_its_holder(tmp_path):
    lane = tmp_path / "lane"
    lane.mkdir()
    holder = subprocess.Popen(
        [
            "perl",
            "-e",
            'open F, ">>", shift or die; use Fcntl ":flock"; flock(F, LOCK_EX) or die; $| = 1; print "held\\n"; sleep 120',
            str(lane / "admit.lock"),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    e = lane_env(tmp_path, SP2_LANE_CONTENDED_S="1", SP2_LANE_CONTENDED_EVERY_S="1", SP2_LANE_ADMIT_S="1")
    err = tmp_path / "err.txt"
    try:
        assert holder.stdout is not None and holder.stdout.readline() == "held\n"  # the holder has the lock before the lane's first try
        with err.open("w") as fh:
            job = subprocess.Popen(["sh", str(LANE), "-m", "0.5", "1", "true"], env=e, stderr=fh, stdout=subprocess.DEVNULL)
            deadline = time.monotonic() + 60  # (a loaded machine: CI ran it beside the whole suite, 12-01)
            while time.monotonic() < deadline and not ("holders: perl(" in err.read_text() and job.poll() is None):
                time.sleep(0.2)
            job.terminate()
            job.wait(timeout=10)
    finally:
        holder.kill()
        holder.wait(timeout=10)
    text = err.read_text()
    assert "the admit lock has been contended for" in text, text
    assert "holders: perl(" in text, text  # the holder is named, as felix-state.sh names it
