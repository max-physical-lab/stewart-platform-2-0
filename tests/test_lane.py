"""tools/lane.sh: a job takes as many slots as it runs workers; a narrow one
starts beside a wide one, a job that does not fit waits for its slots, the
old single lock counts as 4 slots, and the job's exit status comes back."""

import os
import subprocess
import time
from pathlib import Path

import pytest

LANE = Path(__file__).resolve().parent.parent / "tools" / "lane.sh"


def lane(tmp: Path, slots: int, n: int, cmd: str, **kw) -> subprocess.Popen:
    env = {**os.environ, "SP2_LANE_DIR": str(tmp / "lane"), "SP2_LANE_LEGACY": str(tmp / "heavy.lock"),
           "SP2_LANE_SLOTS": str(slots)}
    return subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", cmd], env=env, stderr=subprocess.PIPE, text=True, **kw)


def until(p: Path, timeout: float = 10) -> None:
    end = time.monotonic() + timeout
    while not p.exists():
        assert time.monotonic() < end, f"{p.name} never appeared"
        time.sleep(0.05)


def test_a_narrow_job_runs_beside_a_wide_one_and_a_wide_one_waits(tmp_path):
    go = tmp_path / "go"
    wide = lane(tmp_path, 3, 2, f'echo $SP2_WORKERS > {tmp_path}/w1; while [ ! -e {go} ]; do sleep 0.05; done')
    until(tmp_path / "w1")
    narrow = lane(tmp_path, 3, 1, f"echo $SP2_WORKERS > {tmp_path}/n1")
    assert narrow.wait(10) == 0, narrow.stderr.read()  # the third slot: no wait behind the wide job
    other = lane(tmp_path, 3, 2, f"touch {tmp_path}/w2")
    time.sleep(3)  # a scan and a retry
    assert not (tmp_path / "w2").exists(), "two 2-slot jobs ran in a 3-slot lane"
    go.touch()
    assert wide.wait(10) == 0 and other.wait(10) == 0
    assert (tmp_path / "w1").read_text().strip() == "2" and (tmp_path / "n1").read_text().strip() == "1"
    assert "waiting for 2 of 3 slots" in other.stderr.read()


def test_a_wide_waiter_is_not_starved_by_narrow_ones(tmp_path):
    """Queued first, a 2-slot job gets the slots as they free; a 1-slot job queued later does not
    take the one slot that frees first."""
    go1, go2 = tmp_path / "go1", tmp_path / "go2"
    held = [lane(tmp_path, 3, 2, f"touch {tmp_path}/a; while [ ! -e {go1} ]; do sleep 0.05; done"),
            lane(tmp_path, 3, 1, f"touch {tmp_path}/b; while [ ! -e {go2} ]; do sleep 0.05; done")]
    until(tmp_path / "a")
    until(tmp_path / "b")
    wide = lane(tmp_path, 3, 2, f"date +%s.%N > {tmp_path}/w; sleep 1")
    time.sleep(1.5)  # queued first
    narrow = lane(tmp_path, 3, 1, f"touch {tmp_path}/x")
    time.sleep(1)
    go2.touch()  # one slot free: the wide job's, not yet enough for it
    time.sleep(3)
    assert not (tmp_path / "x").exists(), "the narrow job took the slot the older wide job waits for"
    go1.touch()
    assert all(p.wait(15) == 0 for p in [*held, wide, narrow])
    assert (tmp_path / "x").exists() and not list((tmp_path / "lane" / "queue").iterdir())


def test_the_old_lock_counts_as_four_slots(tmp_path):
    go = tmp_path / "go"
    old = subprocess.Popen(["lockf", "-k", str(tmp_path / "heavy.lock"), "sh", "-c",
                            f"touch {tmp_path}/held; while [ ! -e {go} ]; do sleep 0.05; done"])
    until(tmp_path / "held")
    assert lane(tmp_path, 5, 1, "true").wait(10) == 0  # 5 - 4 = 1 spare
    two = lane(tmp_path, 5, 2, f"touch {tmp_path}/two")
    time.sleep(3)
    assert not (tmp_path / "two").exists()
    go.touch()
    assert old.wait(10) == 0 and two.wait(10) == 0


@pytest.mark.parametrize(("code", "want"), [(0, 0), (3, 3), (75, 1)])  # 75 is lockf's "held": the job's own is 1
def test_the_jobs_exit_status(tmp_path, code, want):
    assert lane(tmp_path, 2, 1, f"exit {code}").wait(10) == want


def test_memory_sets_the_slots(tmp_path):
    """(RAM − 6 GB) / 3 GB, within 1 … the cores (16 GB oscar: 3)."""
    sysctl = lambda k: int(subprocess.run(["sysctl", "-n", k], capture_output=True, text=True).stdout)  # noqa: E731
    want = min(max((sysctl("hw.memsize") // 2**30 - 6) // 3, 1), sysctl("hw.ncpu"))
    env = {k: v for k, v in os.environ.items() if k != "SP2_LANE_SLOTS"} | {"SP2_LANE_DIR": str(tmp_path)}
    r = subprocess.run(["sh", str(LANE), "99", "true"], env=env, capture_output=True, text=True)
    assert r.returncode == 2 and f"the lane has {want}" in r.stderr


@pytest.mark.parametrize("args", [[], ["0", "true"], ["x", "true"], ["2"], ["3", "true"]])
def test_usage(tmp_path, args):
    env = {**os.environ, "SP2_LANE_DIR": str(tmp_path), "SP2_LANE_SLOTS": "2"}
    assert subprocess.run(["sh", str(LANE), *args], env=env, capture_output=True).returncode == 2
